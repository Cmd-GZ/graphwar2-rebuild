//! 演示与装配检查使用的客户端容器。
//!
//! 原版注册序来自 `GraphwarGameClient::new`。实时客户端由
//! [`crate::graphwar_game_client::GraphwarGameClient`] 自行构造。
//! 两处均以 TypeId 为键。演示容器的类型与交互档位分列如下。
//!
//! ```text
//! 原版 GraphwarGameClient::new（arm64 0x409c70 / x86 0x517690）22 条 add_module
//!   ├─ 每条的型 = 调用点前一条 `bl <Type>::new` 的符号名（arm64 .symtab 原文）
//!   ├─ 每条的型 = add_module 里那个 `dyn Any` vtable 的 drop glue 名（交叉复核；
//!   │             3 个 72 字节型的 drop glue 被 LLVM 合并，见 §41 的"合并"一节）
//!   └─ 顺序 = 调用点地址序；两侧的 `size_of::<RefCell<M>>` 序列 22 个字**逐位相等**
//! ```
//!
//! # 22 条注册序（`Wired::ALL`，与 [`SLOTS`] 一一对应）
//!
//! 「档位」一列 = **槽位复原档位**（本节下一节有判据；字符串就是
//! [`Wired::status`] / `module_slot_status()` 的返回值）；「证据」一列是**类型/布局**的档位。
//!
//! | # | 原版类型 | `size_of::<M>()` | arm64 `<Type>::new` | 我方类型 | 档位 | 证据 |
//! |---|---|---|---|---|---|---|
//! | 1 | `GraphwarTickHandler` | 72 | `0x40b528` | [`GraphwarTickHandler`] | `wired` | 〔观测〕Linux `0x519630`、`0x519840` |
//! | 2 | `GraphwarClientConnectionHandler` | 112 | `0x48b048` | [`GraphwarClientConnectionHandler`] | `wired` | 〔观测〕Linux `0x4599f0` 注册 26 条，见验证方法第 27 节 |
//! | 3 | `GraphwarLocalPlayerManager` | 64 | 内联（`0x409eac` 处 `alloc 0x58`；x86 `0x51792a` 同一条） | [`GraphwarLocalPlayerManager`] | `wired` | 类型**观测**；布局**逐字段观测**（64 B / 8 条写入点，`docs/16` §54.3）；事件流**指令级** |
//! | 4 | `GraphwarPlayerManager` | 72 | `0x49d170` | [`GraphwarPlayerManager`] | `wired` | 类型**观测**；事件流**指令级**（任务 40，§50） |
//! | 5 | `GraphwarSoldierManager` | 72 | `0x49d590` | [`SoldierTable`] | `wired` | 类型**观测**；布局**逐字段观测**（72 B = 0x18 头 + 48 表，模块 §2）；事件流**指令级**（x86 `0x455760`，含 `add_soldier` 内联块 `0x474a10`） |
//! | 6 | `GraphwarPlanePosManager` | 24 | `0x3b89a0` | [`GraphwarPlanePosManager`] | `wired` | 〔观测〕位置表与两条订阅，见客户端第 44 节 |
//! | 7 | `GraphwarGameStateManager` | 296 | `0x4ade6c` | [`GraphwarGameStateManager`] | `wired` | 七条订阅和初态通知见 `tools/state_callbacks_oracle.py` |
//! | 8 | `GraphwarFunctionManager` | 32 | 内联 | [`GraphwarFunctionManager`] | `wired` | 〔观测〕原版无订阅，发布 35/36/37 |
//! | 9 | `GraphwarTargetManager` | 72 | `0x3dae34` | [`GraphwarTargetManager`] | `wired` | 类型**观测** |
//! | 10 | `GraphwarTeamManager` | 32 | `0x49960c` | [`TeamTable`] | `wired` | 类型**观测**；事件流**指令级**（任务 40，§50） |
//! | 11 | `GraphwarLifeManager` | 72 | `0x4977b8` | [`LifeState`] | `wired` | 类型**观测** |
//! | 12 | `GraphwarObstacleManager` | 80 | `0x426300` | [`GraphwarObstacleManager`] | `wired` | 〔观测〕Linux `0x3f2360`、`0x3f20f0` |
//! | 13 | `GraphwarTurnManager` | 32 | `0x49adf8` | [`GraphwarTurnManager`] | `wired` | 类型**观测**；布局 32 B；事件流**指令级**（任务 40，§50） |
//! | 14 | `GraphwarEffectManager` | 72 | `0x40bc0c` | [`GraphwarEffectManager`] | `wired` | 类型**观测**；事件流**指令级**（任务 40，§50） |
//! | 15 | `GraphwarModeManager` | 32 | `0x498090` | [`GraphwarModeManager`] | `wired` | 类型**观测**；布局**新解**（32 B，§50） |
//! | 16 | `GraphwarGraphicsManager` | 168 | `0x49e394` | [`GraphwarGraphicsManager`] | `wired` | 类型**观测**；布局**逐字段观测**（168 = 0x18 头 + 3×0x30，模块 §2.2）；事件流**指令级**（x86 `0x469390`，第三处重播 tag = 55） |
//! | 17 | `GraphwarEntityEffectManager` | 72 | `0x3e9f40` | [`GraphwarEntityEffectManager`] | `wired` | 类型**观测**；事件流**指令级**（任务 40，§50） |
//! | 18 | `GraphwarComputerPlayerManager` | 72 | `0x4b02a4` | [`ComputerPlayers`] | `wired` | 任务 79：3 订阅 + 5 发布 + `state` 3/1 写入点 + 10 条交互 |
//! | 19 | `FunctionHistoryRecorder` | 48 | `0x49d9a0` | [`FunctionHistoryRecorder`] | `wired` | 类型**观测**；布局**逐字段观测**（48 = Vec + 弱自句柄 + 通道 + 容器弱引用）；事件流**指令级**（x86 `0x3f10a0`/`0x3f0e40`，**发 0 条**）；33/35 已裁决 |
//! | 20 | `GraphwarNameManager` | 72 | `0x40af68` | [`GraphwarNameManager`] | `wired` | 类型**观测**；布局**逐字段观测**（72 B 全解，`docs/16` §54.3）；事件流**指令级**（x86 `0x519100`） |
//! | 21 | `GraphwarColorManager` | 120 | `0x49cbe8` | [`GraphwarColorManager`] | `wired` | 类型**观测**；布局**逐字段观测**（120 = 0x18 头 + 2×0x30，模块 §6）；事件流**指令级**（x86 `0x465620`） |
//! | 22 | `GraphwarRankManager` | 72 | `0x498d2c` | [`GraphwarRankManager`] | `wired` | 类型**观测**；事件流**指令级**（x86 `0x454f30`）；`+0x08` 序列化口径仍**推断** |
//!
//! **顺序的档位是"逐位"**：两个二进制里 22 条调用的
//! `size_of::<RefCell<M>>` 序列完全相同
//! （`80,120,72,80,80,32,304,40,80,40,80,88,40,80,40,176,80,80,56,80,128,80`），
//! 逐字对得上，所以"位置 → 尺寸"没有错位的余地；"尺寸 → 型"由 arm64 的符号给出。
//!
//! **22 条里没有重复型**（22 个型各一次；25 型中客户端注册 22 个，
//! 缺的 3 个是 `GraphwarBanList` / `GraphwarServerConnectionHandler` / `GraphwarGameRecorder`
//! —— 全 `.text` 扫下来，这 3 个的 `add_module` 调用点只在
//! `game_server_thread`（20 条，含前两个）与 `GraphwarBackend::start_*`（各 1 条）里）。
//!
//! # 演示容器与实时客户端
//!
//! `wired` 记录可用类型取回、收发方向有指令依据并有最小交互检查的槽。
//! 此处的 22 槽演示容器全部使用原版复原管理器类型（`22` [`SlotKind::RealType`]、
//! `0` [`SlotKind::Stub`]），含第 13 槽 [`GraphwarTurnManager`] 与第 19 槽
//! [`FunctionHistoryRecorder`]。真实客户端 [`crate::graphwar_game_client::GraphwarGameClient`]
//! 同样统一使用 22 个具体类型，与该演示容器分别构造。
//!
//! 演示时钟、连接、状态、函数和障碍管理器共用一条本地事件队列。位置管理器
//! 向外层 KernelBus 发布。其余独立探针保留原有测试数据及各自的收集入口。
//! 订阅回调使用弱引用，开始下一局时连同事件处理器重新注册。
//! [`RootWiring::interaction_selftest`] 的返回值仅作回归检查，原版依据见
//! `fixtures/game_client_truth.jsonl` 和 `fixtures/client_connection_truth.jsonl`。
//!
//! ```text
//! RootWiring::interaction_selftest() -> Vec<(&str, String)>
//! RootWiring::interaction_selftest_strings() -> Vec<String>   # "名字=值"
//! slot_status(&str) -> "wired" | "layout" | "assembled" | "stub" | "placeholder" | "unknown"
//! SLOT_WIRED / SLOT_LAYOUT / SLOT_ASSEMBLED / SLOT_STUB / SLOT_PLACEHOLDER / SLOT_UNKNOWN / SLOT_TIERS
//! ```
//!
//! 引擎那一侧（`GraphwarRootNode`）只调用这些，**不碰 `HashMap` 的内部**。

use std::cell::RefCell;
use std::rc::Rc;

use crate::_scaffold::re_meta::{
    self, graphwar_graphics_manager::GraphicsKind, graphwar_module_container,
};
use crate::_scaffold::events::Event;
use crate::function_history_recorder::FunctionHistoryRecorder;
use crate::_scaffold::offline_match::GraphwarGameStateManager;
use crate::graphwar_color_manager::GraphwarColorManager;
use crate::graphwar_computer_player_manager::ComputerPlayers;
use crate::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
use crate::graphwar_life_manager::{
    LifeState,
};
use crate::graphwar_local_player_manager::{
    GraphwarLocalPlayerManager, LocalPlayerProfile,
};
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_name_manager::GraphwarNameManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_rank_manager::GraphwarRankManager;
use crate::_scaffold::shot_settle::Target;
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, TeamTable};
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::_scaffold::turn_probe::Team;
use crate::graphwar_turn_manager::{GraphwarTurnManager, TurnHolder, TurnMode};
use crate::_scaffold::server::RoomState;
use crate::graphwar_client_connection_handler::{ConnectionState, GraphwarClientConnectionHandler};
use crate::graphwar_function_manager::GraphwarFunctionManager;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use std::net::TcpStream;
// 任务 36：24 B 布局 + 位置表行为（`src/graphwar_plane_pos_manager.rs`，`docs/16` §44）
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_plane_pos_manager::{GraphwarPlanePosManager, POS_INFO_EVENT_TAG, SUBSCRIBED};

// ---------------------------------------------------------------------------
// 1. 装哪 22 个、按什么序（名字是 `graphwar_module_container::MODULES` 的原文）
// ---------------------------------------------------------------------------

/// 本层真正装进容器的 manager。**名字取 [`graphwar_module_container::MODULES`] 的原文**，
/// **顺序 = 原版 `GraphwarGameClient::new` 的注册序**（`docs/16-client.md` §41）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Wired {
    /// 72 B，连接确认后发 TickRequest。
    TickHandler,
    /// 112 B，演示装配保持离线。
    ClientConnectionHandler,
    /// `GraphwarLocalPlayerManager`（64 字节）⇔ [`GraphwarLocalPlayerManager`]。
    LocalPlayerManager,
    /// `GraphwarPlayerManager`（72 字节）⇔ [`GraphwarPlayerManager`]。
    PlayerManager,
    /// `GraphwarSoldierManager`（72 字节）⇔ [`SoldierTable`]。
    SoldierManager,
    /// 24 B，向 KernelBus 共享队列发布位置。
    /// 档位 `wired`（订 2 / 发 1 / 处理 1 + 9 条交互断言，`docs/16` §44）。
    PlanePosManager,
    /// `GraphwarGameStateManager`（296 字节）。
    GameStateManager,
    /// 32 B，按类型取本局时钟。
    FunctionManager,
    /// `GraphwarTargetManager`（72 字节）⇔ [`GraphwarTargetManager`]。
    TargetManager,
    /// `GraphwarTeamManager`（32 字节）⇔ [`TeamTable`]。
    TeamManager,
    /// `GraphwarLifeManager`（72 字节）⇔ [`LifeState`]。
    LifeManager,
    /// 80 B，按精确 tick 销毁障碍。
    ObstacleManager,
    /// `GraphwarTurnManager`（32 字节）⇔ [`GraphwarTurnManager`]。
    TurnManager,
    /// `GraphwarEffectManager`（72 字节）⇔ [`GraphwarEffectManager`]。
    EffectManager,
    /// `GraphwarModeManager`（32 字节）⇔ [`GraphwarModeManager`]。
    ModeManager,
    /// `GraphwarGraphicsManager`（168 字节）⇔ [`GraphwarGraphicsManager`]。
    GraphicsManager,
    /// `GraphwarEntityEffectManager`（72 字节）⇔ [`GraphwarEntityEffectManager`]。
    EntityEffectManager,
    /// `GraphwarComputerPlayerManager`（72 字节）⇔ [`ComputerPlayers`]。
    ComputerPlayerManager,
    /// `FunctionHistoryRecorder`（48 字节）⇔ [`FunctionHistoryRecorder`]。
    FunctionHistoryRecorder,
    /// `GraphwarNameManager`（72 字节）⇔ [`GraphwarNameManager`]。
    NameManager,
    /// `GraphwarColorManager`（120 字节）⇔ [`GraphwarColorManager`]。
    ColorManager,
    /// `GraphwarRankManager`（72 字节）⇔ [`GraphwarRankManager`]。
    RankManager,
}

/// 演示容器实际存储的类型来源，与交互检查档位分开记录。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SlotKind {
    /// 直接注册复原模块类型。
    RealType,
    /// 演示容器使用的独立探针。实时客户端另有完整的原版类型装配。
    Stub,
}

/// 一个注册槽的台账（[`SLOTS`] 的元素）。
///
/// `size` / `arm64_new` 是**原版的数**；`our_type` 是**我方**的类型路径（`"—"` = 里面什么都没有）。
#[derive(Debug, Clone, Copy)]
pub struct Slot {
    /// 本层的枚举。
    pub wired: Wired,
    /// 原版类型名（`MODULES[i].name` 的原文）。
    pub type_name: &'static str,
    /// 原版模块文件名（不带 `.rs`）。
    pub module_path: &'static str,
    /// `size_of::<M>()`（= `dyn Any` vtable 的 size 字 − 8；两架构相同）。
    pub size: u32,
    /// arm64 2.0.60 里 `<Type>::new` 的地址；`0` = 该型构造在调用点**被内联**
    /// （`LocalPlayerManager` / `FunctionManager` 两个，见 [`Slot::new_note`]）。
    pub arm64_new: u32,
    /// 演示容器中按 TypeId 获取的实际类型。
    pub our_type: &'static str,
    /// 容器类型来源（原版模块类型 / `_scaffold` 包装）——**不是档位**，见 [`SlotKind`]。
    pub kind: SlotKind,
}

impl Slot {
    /// 这一槽的类型名是从哪条指令读出来的（给人读的一句话，不是新证据）。
    pub const fn new_note(&self) -> &'static str {
        match self.wired {
            Wired::LocalPlayerManager => {
                "构造被内联在调用点：`0x409eac` 处 `alloc(0x58, 8)`（0x58−0x18 = 64 = size_of::<M>()），\
                 类型由 vtable 的 `drop_in_place<RefCell<GraphwarLocalPlayerManager>>` 给出"
            }
            Wired::FunctionManager => {
                "构造经 `Rc::<RefCell<M>>::new_cyclic_in`（arm64 `0x40a158`，`GraphwarFunctionManager::new` \
                 被内联进闭包），类型由 vtable 的 `drop_in_place<RefCell<GraphwarFunctionManager>>` 给出"
            }
            _ => "调用点前一条 `bl <Type>::new` 的符号名（arm64 `.symtab` 原文）",
        }
    }
}

// ---------------------------------------------------------------------------
// 2. 22 条的逐条台账（顺序 = 注册序 = 原版调用序）
// ---------------------------------------------------------------------------
//
// ⚠️ 这张表与 `graphwar_module_container::MODULES` 是**两个不同的东西**：
//    MODULES = 25 个被注册的**类型**（按模块名字典序，查地址用）；
//    SLOTS   = 一个**装配点**（`GraphwarGameClient::new`）发出的 22 条调用，**有序**。
//    两者用 `type_name` 关联，单测里核对（名字在 MODULES 里 + 尺寸一致）。

/// 22 条注册槽，顺序 = 原版 `GraphwarGameClient::new` 的调用序。
pub const SLOTS: [Slot; Wired::COUNT] = [
    Slot { wired: Wired::TickHandler, type_name: "GraphwarTickHandler",
           module_path: "graphwar_tick_handler", size: 72, arm64_new: 0x40b528,
           our_type: "graphwar_tick_handler::GraphwarTickHandler", kind: SlotKind::RealType },
    Slot { wired: Wired::ClientConnectionHandler, type_name: "GraphwarClientConnectionHandler",
           module_path: "graphwar_client_connection_handler", size: 112, arm64_new: 0x48b048,
           our_type: "graphwar_client_connection_handler::GraphwarClientConnectionHandler", kind: SlotKind::RealType },
    Slot { wired: Wired::LocalPlayerManager, type_name: "GraphwarLocalPlayerManager",
           module_path: "graphwar_local_player_manager", size: 64, arm64_new: 0,
           our_type: "graphwar_local_player_manager::GraphwarLocalPlayerManager",
           kind: SlotKind::RealType },
    Slot { wired: Wired::PlayerManager, type_name: "GraphwarPlayerManager",
           module_path: "graphwar_player_manager", size: 72, arm64_new: 0x49d170,
           our_type: "graphwar_player_manager::GraphwarPlayerManager", kind: SlotKind::RealType },
    Slot { wired: Wired::SoldierManager, type_name: "GraphwarSoldierManager",
           module_path: "graphwar_soldier_manager", size: 72, arm64_new: 0x49d590,
           our_type: "graphwar_soldier_manager::SoldierTable", kind: SlotKind::RealType },
    Slot { wired: Wired::PlanePosManager, type_name: "GraphwarPlanePosManager",
           module_path: "graphwar_plane_pos_manager", size: 24, arm64_new: 0x3b89a0,
           our_type: "graphwar_plane_pos_manager::GraphwarPlanePosManager", kind: SlotKind::RealType },
    Slot { wired: Wired::GameStateManager, type_name: "GraphwarGameStateManager",
           module_path: "graphwar_game_state_manager", size: 296, arm64_new: 0x4ade6c,
           our_type: "graphwar_game_state_manager::GraphwarGameStateManager", kind: SlotKind::RealType },
    Slot { wired: Wired::FunctionManager, type_name: "GraphwarFunctionManager",
           module_path: "graphwar_function_manager", size: 32, arm64_new: 0,
           our_type: "graphwar_function_manager::GraphwarFunctionManager", kind: SlotKind::RealType },
    Slot { wired: Wired::TargetManager, type_name: "GraphwarTargetManager",
           module_path: "graphwar_target_manager", size: 72, arm64_new: 0x3dae34,
           our_type: "graphwar_target_manager::GraphwarTargetManager", kind: SlotKind::RealType },
    Slot { wired: Wired::TeamManager, type_name: "GraphwarTeamManager",
           module_path: "graphwar_team_manager", size: 32, arm64_new: 0x49960c,
           our_type: "graphwar_team_manager::TeamTable", kind: SlotKind::RealType },
    Slot { wired: Wired::LifeManager, type_name: "GraphwarLifeManager",
           module_path: "graphwar_life_manager", size: 72, arm64_new: 0x4977b8,
           our_type: "graphwar_life_manager::LifeState", kind: SlotKind::RealType },
    Slot { wired: Wired::ObstacleManager, type_name: "GraphwarObstacleManager",
           module_path: "graphwar_obstacle_manager", size: 80, arm64_new: 0x426300,
           our_type: "graphwar_obstacle_manager::GraphwarObstacleManager", kind: SlotKind::RealType },
    Slot { wired: Wired::TurnManager, type_name: "GraphwarTurnManager",
           module_path: "graphwar_turn_manager", size: 32, arm64_new: 0x49adf8,
           our_type: "graphwar_turn_manager::GraphwarTurnManager", kind: SlotKind::RealType },
    Slot { wired: Wired::EffectManager, type_name: "GraphwarEffectManager",
           module_path: "graphwar_effect_manager", size: 72, arm64_new: 0x40bc0c,
           our_type: "graphwar_effect_manager::GraphwarEffectManager", kind: SlotKind::RealType },
    Slot { wired: Wired::ModeManager, type_name: "GraphwarModeManager",
           module_path: "graphwar_mode_manager", size: 32, arm64_new: 0x498090,
           our_type: "graphwar_mode_manager::GraphwarModeManager", kind: SlotKind::RealType },
    Slot { wired: Wired::GraphicsManager, type_name: "GraphwarGraphicsManager",
           module_path: "graphwar_graphics_manager", size: 168, arm64_new: 0x49e394,
           our_type: "graphwar_graphics_manager::GraphwarGraphicsManager",
           kind: SlotKind::RealType },
    Slot { wired: Wired::EntityEffectManager, type_name: "GraphwarEntityEffectManager",
           module_path: "graphwar_entity_effect_manager", size: 72, arm64_new: 0x3e9f40,
           our_type: "graphwar_entity_effect_manager::GraphwarEntityEffectManager",
           kind: SlotKind::RealType },
    Slot { wired: Wired::ComputerPlayerManager, type_name: "GraphwarComputerPlayerManager",
           module_path: "graphwar_computer_player_manager", size: 72, arm64_new: 0x4b02a4,
           our_type: "graphwar_computer_player_manager::ComputerPlayers",
           kind: SlotKind::RealType },
    Slot { wired: Wired::FunctionHistoryRecorder, type_name: "FunctionHistoryRecorder",
           module_path: "function_history_recorder", size: 48, arm64_new: 0x49d9a0,
           our_type: "function_history_recorder::FunctionHistoryRecorder", kind: SlotKind::RealType },
    Slot { wired: Wired::NameManager, type_name: "GraphwarNameManager",
           module_path: "graphwar_name_manager", size: 72, arm64_new: 0x40af68,
           our_type: "graphwar_name_manager::GraphwarNameManager", kind: SlotKind::RealType },
    Slot { wired: Wired::ColorManager, type_name: "GraphwarColorManager",
           module_path: "graphwar_color_manager", size: 120, arm64_new: 0x49cbe8,
           our_type: "graphwar_color_manager::GraphwarColorManager", kind: SlotKind::RealType },
    Slot { wired: Wired::RankManager, type_name: "GraphwarRankManager",
           module_path: "graphwar_rank_manager", size: 72, arm64_new: 0x498d2c,
           our_type: "graphwar_rank_manager::GraphwarRankManager", kind: SlotKind::RealType },
];

// ---------------------------------------------------------------------------
// 2b. 档位字符串（**四档 + 两个"这里没有这个槽"的答案**；判据见模块文档顶部那一节）
// ---------------------------------------------------------------------------
//
// ⚠️ 这一组字符串是**对外契约**：`graphwar_root_node_class::module_slot_status()` 原样返回它们，
// `client/tools/assemble_check.gd` 逐槽断言它们。改这里就必须**同批**改那个脚本——
// 任务 28 处理的正是"上一轮只改了注释、字符串没改"留下的坑。

/// 档位：**已接容器 + 已接事件流 + 有最小交互断言**（三件齐）。
///
/// "事件流已接"= 订阅/发两个方向都按原版逐条对照过（原版没有的就该是零条，零条也算对照过）；
/// "有最小交互断言"= [`RootWiring::interaction_selftest`] 覆盖这一槽。
pub const SLOT_WIRED: &str = "wired";
/// 档位：**原版字段布局已逐字段解出**（有证据档），但**不满足** [`SLOT_WIRED`]
/// （事件流没接全 / 没有最小交互断言）。
pub const SLOT_LAYOUT: &str = "layout";
/// 档位：容器里装的是**我方复原类型**（能按类型取回并调用），但**不满足**上面两条。
pub const SLOT_ASSEMBLED: &str = "assembled";
/// 档位：**我方形状占位**——原版这一型的**字段布局未知**，容器里也没有能表达它的类型。
pub const SLOT_STUB: &str = "stub";
/// **不是档位**：原版 25 型里有它，但**这个装配点不注册**它（客户端 22 条 `add_module` 里没有）。
pub const SLOT_PLACEHOLDER: &str = "placeholder";
/// **不是档位**：原版 25 型里也没有这个名字。
pub const SLOT_UNKNOWN: &str = "unknown";

/// 一个槽可能报的四档，**由高到低**（顺序 = 判据的判断序；给断言/文档遍历用）。
pub const SLOT_TIERS: [&str; 4] = [SLOT_WIRED, SLOT_LAYOUT, SLOT_ASSEMBLED, SLOT_STUB];

/// 四档的**现值计数**（顺序同 [`SLOT_TIERS`]；合计 = [`Wired::COUNT`] = 22）。
pub const WIRED_TIER_COUNT: usize = 22;
/// 见 [`WIRED_TIER_COUNT`]。
pub const LAYOUT_TIER_COUNT: usize = 0;
/// 见 [`WIRED_TIER_COUNT`]。
pub const ASSEMBLED_TIER_COUNT: usize = 0;
/// 见 [`WIRED_TIER_COUNT`]。**任务 36 起为 0**——22 个槽里没有一个报 `stub` 了。
pub const STUB_TIER_COUNT: usize = 0;

// 编译期闸：四档计数必须正好铺满 22 个槽（改名/加槽时先红这里，别等断言的数字对不上）
const _: () = assert!(
    WIRED_TIER_COUNT + LAYOUT_TIER_COUNT + ASSEMBLED_TIER_COUNT + STUB_TIER_COUNT == Wired::COUNT,
    "四档计数必须合计 22"
);

impl Wired {
    /// 本层装了几个（**= 原版 `GraphwarGameClient::new` 的 22 条 `add_module`**）。
    pub const COUNT: usize = 22;

    /// 演示容器里直接取回的复原类型（22/22 全部为原版复原管理器类型）。
    pub const REAL_COUNT: usize = 22;

    /// 演示容器中剩余探针槽数（当前为 0）。
    pub const STUB_COUNT: usize = Wired::COUNT - Wired::REAL_COUNT;

    /// 全部 22 个，顺序 = **原版注册序**（`docs/16-client.md` §41 的表）。
    pub const ALL: [Wired; Self::COUNT] = [
        Wired::TickHandler,
        Wired::ClientConnectionHandler,
        Wired::LocalPlayerManager,
        Wired::PlayerManager,
        Wired::SoldierManager,
        Wired::PlanePosManager,
        Wired::GameStateManager,
        Wired::FunctionManager,
        Wired::TargetManager,
        Wired::TeamManager,
        Wired::LifeManager,
        Wired::ObstacleManager,
        Wired::TurnManager,
        Wired::EffectManager,
        Wired::ModeManager,
        Wired::GraphicsManager,
        Wired::EntityEffectManager,
        Wired::ComputerPlayerManager,
        Wired::FunctionHistoryRecorder,
        Wired::NameManager,
        Wired::ColorManager,
        Wired::RankManager,
    ];

    /// 原版类型名（`MODULES[i].name` 的原文）。
    pub const fn type_name(self) -> &'static str {
        match self {
            Wired::TickHandler => "GraphwarTickHandler",
            Wired::ClientConnectionHandler => "GraphwarClientConnectionHandler",
            Wired::LocalPlayerManager => "GraphwarLocalPlayerManager",
            Wired::PlayerManager => "GraphwarPlayerManager",
            Wired::SoldierManager => "GraphwarSoldierManager",
            Wired::PlanePosManager => "GraphwarPlanePosManager",
            Wired::GameStateManager => "GraphwarGameStateManager",
            Wired::FunctionManager => "GraphwarFunctionManager",
            Wired::TargetManager => "GraphwarTargetManager",
            Wired::TeamManager => "GraphwarTeamManager",
            Wired::LifeManager => "GraphwarLifeManager",
            Wired::ObstacleManager => "GraphwarObstacleManager",
            Wired::TurnManager => "GraphwarTurnManager",
            Wired::EffectManager => "GraphwarEffectManager",
            Wired::ModeManager => "GraphwarModeManager",
            Wired::GraphicsManager => "GraphwarGraphicsManager",
            Wired::EntityEffectManager => "GraphwarEntityEffectManager",
            Wired::ComputerPlayerManager => "GraphwarComputerPlayerManager",
            Wired::FunctionHistoryRecorder => "FunctionHistoryRecorder",
            Wired::NameManager => "GraphwarNameManager",
            Wired::ColorManager => "GraphwarColorManager",
            Wired::RankManager => "GraphwarRankManager",
        }
    }

    /// 原版模块文件名（不带 `.rs`，`MODULES[i].module_path` 的原文）。
    pub const fn module_path(self) -> &'static str {
        match self {
            Wired::TickHandler => "graphwar_tick_handler",
            Wired::ClientConnectionHandler => "graphwar_client_connection_handler",
            Wired::LocalPlayerManager => "graphwar_local_player_manager",
            Wired::PlayerManager => "graphwar_player_manager",
            Wired::SoldierManager => "graphwar_soldier_manager",
            Wired::PlanePosManager => "graphwar_plane_pos_manager",
            Wired::GameStateManager => "graphwar_game_state_manager",
            Wired::FunctionManager => "graphwar_function_manager",
            Wired::TargetManager => "graphwar_target_manager",
            Wired::TeamManager => "graphwar_team_manager",
            Wired::LifeManager => "graphwar_life_manager",
            Wired::ObstacleManager => "graphwar_obstacle_manager",
            Wired::TurnManager => "graphwar_turn_manager",
            Wired::EffectManager => "graphwar_effect_manager",
            Wired::ModeManager => "graphwar_mode_manager",
            Wired::GraphicsManager => "graphwar_graphics_manager",
            Wired::EntityEffectManager => "graphwar_entity_effect_manager",
            Wired::ComputerPlayerManager => "graphwar_computer_player_manager",
            Wired::FunctionHistoryRecorder => "function_history_recorder",
            Wired::NameManager => "graphwar_name_manager",
            Wired::ColorManager => "graphwar_color_manager",
            Wired::RankManager => "graphwar_rank_manager",
        }
    }

    /// 这一槽的**容器类型来源**（真类型 / `_scaffold` 包装）——**不是档位**，见 [`SlotKind`]。
    pub const fn kind(self) -> SlotKind {
        let _ = self;
        SlotKind::RealType
    }

    /// 各槽的交互检查档位。新增类型必须在下方穷举。
    pub const fn status(self) -> &'static str {
        match self {
            Wired::TickHandler
            | Wired::ClientConnectionHandler
            | Wired::FunctionManager
            | Wired::TargetManager
            | Wired::LifeManager
            | Wired::ObstacleManager
            // 任务 40 的第二批 6 个：容器 + 事件流（订阅/发两个方向都指到指令）+ 最小交互断言
            | Wired::TurnManager
            | Wired::PlayerManager
            | Wired::TeamManager
            | Wired::ModeManager
            | Wired::EntityEffectManager
            | Wired::EffectManager
            // 任务 36：24 B 布局逐字段解出 + 订 2/发 1/处理 1 都指到指令 + 9 条交互断言
            | Wired::PlanePosManager
            // 任务 74 的 3 个：2 订阅 + 2 发布（Rank/Name，72 B 逐字段）/ 3 订阅 + 6 发布（LocalPlayer）
            // 加最小交互断言；地址级证据见三份 manager 文件的模块文档 §7–§9 与 docs/161 §2
            | Wired::RankManager
            | Wired::NameManager
            | Wired::LocalPlayerManager
            // 任务 77 的 4 个：Color（2 订阅 + 2 发布 61，120 B 逐字段）/ Soldier（2 订阅 +
            // add_soldier 与整表重播都发 15 + 级联 14，72 B）/ Graphics（2 订阅 + 6 处发布
            // 51/53/55，168 B = 0x18 头 + 3×0x30）/ FunctionHistoryRecorder（1 订阅、
            // **发 0 条**，48 B）。地址级证据见四份模块文档与 docs/161 §2.2
            | Wired::ColorManager
            | Wired::SoldierManager
            | Wired::GraphicsManager
            | Wired::FunctionHistoryRecorder
            // 任务 79：`state` 的 3/1 语义结案（写入点 0x478fe3 / 0x479dfa / 0x47864f，
            // 运行时 3→1→3 三发），配 10 条交互读数 ⇒ 三件齐。地址级证据见
            // `src/graphwar_computer_player_manager.rs` §6/§7 与 `docs/06-verification.md` (6-46)
            | Wired::ComputerPlayerManager
            // 第 7 槽接入七条原版订阅。
            | Wired::GameStateManager => SLOT_WIRED,
        }
    }

    /// 这一槽的台账。
    pub fn slot(self) -> &'static Slot {
        SLOTS.iter().find(|s| s.wired == self).expect("Wired 与 SLOTS 必须一一对应")
    }

    /// 原版类型名 → 本层枚举。未知名字返回 `None`（**不猜**，也不做大小写归一）。
    pub fn from_type_name(name: &str) -> Option<Wired> {
        Self::ALL.into_iter().find(|w| w.type_name() == name)
    }

    /// 原版模块名 → 本层枚举。
    pub fn from_module_path(path: &str) -> Option<Wired> {
        Self::ALL.into_iter().find(|w| w.module_path() == path)
    }
}

/// 这个名字属于本层的装配表吗？（**运行时判据**是 [`RootWiring::has_name`]）
///
/// 两者分工：本函数只看 [`Wired`] 的静态表，`has_name` 真去容器里按 `TypeId` 查。
/// 验收脚本两条都要断言（否则"表里写了"和"真的装进去了"分不开）。
pub fn is_wired_name(name: &str) -> bool {
    Wired::from_type_name(name).is_some()
}

/// 这个名字在原版 25 型台账里吗（[`graphwar_module_container::MODULES`]）。
pub fn is_module_type_name(name: &str) -> bool {
    graphwar_module_container::find(name).is_some()
}

/// 槽位判据（**纯静态**，不看容器）：在装配表里 → [`Wired::status`] 的四档之一；
/// 只在原版 25 型台账里 → `placeholder`；两处都没有 → `unknown`。
///
/// 运行时那一侧（"真的装进去了没有"）是 [`RootWiring::has_name`] / [`RootWiring::retrievable_name`]。
pub fn slot_status(name: &str) -> &'static str {
    match Wired::from_type_name(name) {
        Some(w) => w.status(),
        None if is_module_type_name(name) => SLOT_PLACEHOLDER,
        None => SLOT_UNKNOWN,
    }
}

/// 演示装配采用同一个 TCP 类型，保持未连接状态。
pub type ClientConnection = GraphwarClientConnectionHandler<TcpStream>;

// 旧探针公开路径。实际插入容器的是上面的管理器类型。
pub use crate::_scaffold::function_probe::FunctionTable;
pub use crate::_scaffold::obstacle_probe::ObstacleTable;

// ---------------------------------------------------------------------------
// 4. 演示数据（**我方选择**：不是原版的对局数据）
// ---------------------------------------------------------------------------

/// 一个假士兵。坐标单位与 `Target` 一致（棋盘单位，`x ∈ [-25, 25]`、`y ∈ [-15, 15]`）。
#[derive(Debug, Clone, Copy)]
pub struct DemoSoldier {
    /// 实体 id（真游戏从 1 起，`0` 是"没有射手"的哨兵，见 `graphwar_turn_manager::SOLDIER_ID_NONE`）。
    pub id: i64,
    pub x: f64,
    pub y: f64,
    /// 半径（`Target::radius`；验收夹具里用 `0.5`）。
    pub radius: f64,
    /// 名字标签文本（原版从 `NameManager` / backtracer 来，这里**我方给**）。
    pub name: &'static str,
}

/// 3 个假士兵：队伍一（`x ≤ 0`）两人、队伍二（`x ≥ 0`）一人。
///
/// 左右分布照 `Team` 的观测判据（`graphwar_turn_manager::Team`：`One` = `x ≤ 0` 朝 `+x`，
/// `Two` = `x ≥ 0` 朝 `-x`）；**具体坐标与名字是本层自己选的**，不是原版数据。
pub const DEMO_SOLDIERS: [DemoSoldier; 3] = [
    DemoSoldier { id: 1, x: -15.0, y: -8.0, radius: 0.5, name: "P1-1" },
    DemoSoldier { id: 2, x: -8.0, y: 8.0, radius: 0.5, name: "P1-2" },
    DemoSoldier { id: 3, x: 12.0, y: 4.0, radius: 0.5, name: "P2-1" },
];

/// 一个假玩家：`player_id` + 队伍 + 它的士兵 + 连接号。
#[derive(Debug, Clone, Copy)]
pub struct DemoPlayer {
    pub player_id: i64,
    pub team: Team,
    /// 士兵 id（顺序即轮转顺序；`PlayerTurns` 的"填充顺序"那条未知项不在这里解决）。
    pub soldiers: &'static [i64],
    /// 连接号（`GraphwarPlayerManager` 的 `player_id → connection_id` 那张表）。
    pub connection_id: u32,
}

/// 2 个假玩家：`player_id 1` 拿士兵 1/2，`player_id 2` 拿士兵 3。
pub const DEMO_PLAYERS: [DemoPlayer; 2] = [
    DemoPlayer { player_id: 1, team: Team::One, soldiers: &[1, 2], connection_id: 1 },
    DemoPlayer { player_id: 2, team: Team::Two, soldiers: &[3], connection_id: 2 },
];

/// 演示房间状态：6 个字段**照搬** `tests/graphwar_game_state_manager.rs::room()`
/// （那 6 个取值来自抓包状态同步报文，不是这里编的）。
pub fn demo_room() -> RoomState {
    RoomState {
        room_name: "Graphwar Game".into(),
        game_state: "Setup".into(),
        axis_mode: "EveryUnit".into(),
        function_mode: "NormalFunction".into(),
        turn_mode: "SequentialTurns".into(),
        time_mode: "Timer1m".into(),
    }
}

/// 本机玩家配置：原版来自 `GraphwarPlayerConfig`（`root+0x16a8`），那四个字段
/// （名字 / 皮肤 / 脸 / 帽子）**本仓库没有复原**。
///
/// ⇒ 这里给**空串**：`LocalPlayerManager` 只需要一个能构造的值，
/// 而**编一个资产名**（`"default_skin"` 之类）会变成没有证据的假数据。
pub const DEMO_LOCAL_PROFILE: LocalPlayerProfile = LocalPlayerProfile {
    name: String::new(),
    skin: String::new(),
    face: String::new(),
    hat: String::new(),
};

/// [`DEMO_SOLDIERS`] → `Match::new` 要的 `Vec<Target>`。
pub fn demo_targets() -> Vec<Target> {
    DEMO_SOLDIERS
        .iter()
        .map(|s| Target { id: s.id, x: s.x, y: s.y, radius: s.radius })
        .collect()
}

// ---------------------------------------------------------------------------
// 5. 装载器
// ---------------------------------------------------------------------------

/// 一个**已装配**的模块容器：`Rc<RefCell<GraphwarModuleContainer>>`。
///
/// 原版容器只暴露 `add_module` / `get_module` / `get_module_wk` 三个泛型方法（§22.5），
/// **没有遍历口**；"装了哪几个"这件事在原版里根本不可查（调用者自己知道）。
/// 本层把"按类型查得到"这件事**现查容器**——所有对外回答都是从 `TypeId` 出发的。
#[derive(Clone)]
pub struct RootWiring {
    /// 容器本体（与 `GraphwarGameClient` 持有的是同一种 `Rc<RefCell<_>>`，§22.5）。
    container: Rc<RefCell<GraphwarModuleContainer>>,
    session: Rc<RefCell<DemoSession>>,
}

/// 演示入口沿用界面持有的容器，但每局更换整套内部事件连接。
/// 旧管理器即使还被调试口持有，也只能往旧队列写。
struct DemoSession {
    queue: Rc<RefCell<GraphwarEventQueue>>,
    handler: GraphwarEventHandler,
}

impl DemoSession {
    fn new() -> Self {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let handler = GraphwarEventHandler::new(queue.clone());
        Self { queue, handler }
    }
}

/// `add_module::<M>(Rc::new(RefCell::new(m)))` 的一行版（形状照 §22.5 的
/// `Rc::clone → TypeId::of::<M>() → HashMap::insert`，只是把 `Rc::new` 也写在一处）。
fn add<M: 'static>(container: &mut GraphwarModuleContainer, module: M) {
    container.add_module(Rc::new(RefCell::new(module)));
}

impl RootWiring {
    /// 一个空容器：什么都不装（用来验"按类型查不到"那一侧，别拿它当"装配失败"）。
    pub fn empty() -> Self {
        Self {
            container: Rc::new(RefCell::new(GraphwarModuleContainer::new())),
            session: Rc::new(RefCell::new(DemoSession::new())),
        }
    }

    /// 开局先更换内部队列和订阅表，再按注册顺序安装管理器。
    pub(crate) fn fresh_tick(&self) -> Rc<RefCell<GraphwarTickHandler>> {
        let mut fresh = DemoSession::new();
        let tick = GraphwarTickHandler::new(&mut fresh.handler, fresh.queue.clone());
        *self.session.borrow_mut() = fresh;
        tick
    }

    pub(crate) fn fresh_connection(&self) -> Rc<RefCell<ClientConnection>> {
        let DemoSession { handler, queue } = &mut *self.session.borrow_mut();
        ClientConnection::new(
            handler,
            queue.clone(),
            Rc::downgrade(&self.container),
            (std::net::Ipv6Addr::LOCALHOST, 0).into(),
        )
    }

    pub(crate) fn fresh_plane_pos(
        &self,
        queue: Rc<RefCell<GraphwarEventQueue>>,
    ) -> Rc<RefCell<GraphwarPlanePosManager>> {
        GraphwarPlanePosManager::new(&mut self.session.borrow_mut().handler, queue)
    }

    pub(crate) fn fresh_game_state(&self) -> Rc<RefCell<GraphwarGameStateManager>> {
        let DemoSession { handler, queue } = &mut *self.session.borrow_mut();
        let state = GraphwarGameStateManager::new(
            handler,
            queue.clone(),
            Rc::downgrade(&self.container),
            false,
        );
        handler.process_events();
        state
    }

    pub(crate) fn fresh_functions(&self) -> Rc<RefCell<GraphwarFunctionManager>> {
        GraphwarFunctionManager::new(self.session_queue(), Rc::downgrade(&self.container))
    }

    pub(crate) fn fresh_effects(&self) -> Rc<RefCell<GraphwarEffectManager>> {
        let DemoSession { handler, queue } = &mut *self.session.borrow_mut();
        GraphwarEffectManager::new(handler, queue.clone(), Rc::downgrade(&self.container))
    }

    pub(crate) fn fresh_obstacles(&self) -> Rc<RefCell<GraphwarObstacleManager>> {
        let DemoSession { handler, queue } = &mut *self.session.borrow_mut();
        GraphwarObstacleManager::new(handler, queue.clone(), Rc::downgrade(&self.container))
    }

    pub(crate) fn fresh_turns(&self) -> Rc<RefCell<GraphwarTurnManager>> {
        let DemoSession { handler, queue } = &mut *self.session.borrow_mut();
        GraphwarTurnManager::new(handler, queue.clone(), Rc::downgrade(&self.container))
    }

    pub(crate) fn fresh_history(&self) -> Rc<RefCell<FunctionHistoryRecorder>> {
        let DemoSession { handler, queue } = &mut *self.session.borrow_mut();
        FunctionHistoryRecorder::new(handler, queue.clone(), Rc::downgrade(&self.container))
    }

    pub(crate) fn session_queue(&self) -> Rc<RefCell<GraphwarEventQueue>> {
        self.session.borrow().queue.clone()
    }

    /// 将内部队列的事件交给真实订阅者，保留出队载荷供 KernelBus 观察。
    pub(crate) fn pump_session(&self) -> Vec<GraphwarEvent> {
        let mut entries = Vec::new();
        let mut session = self.session.borrow_mut();
        while let Some((entry, _)) = session.handler.process_next_event() {
            entries.push(entry);
        }
        entries
    }

    pub fn assemble_demo() -> Self {
        Self::assemble_demo_with_queue(Rc::default())
    }

    /// 按 `0x517690` 的注册顺序构造，演示数据从 DEMO_PLAYERS 填入。
    pub fn assemble_demo_with_queue(queue: Rc<RefCell<GraphwarEventQueue>>) -> Self {
        let mut c = GraphwarModuleContainer::new();

        let wiring = Self::empty();
        c.add_module(wiring.fresh_tick());
        c.add_module(wiring.fresh_connection());

        // ③ GraphwarLocalPlayerManager —— 本机玩家（配置四个字段我方给空串）。
        add(&mut c, GraphwarLocalPlayerManager::standalone(DEMO_LOCAL_PROFILE));

        // ④ GraphwarPlayerManager —— `player_id → connection_id` 那张表。
        let mut players = GraphwarPlayerManager::default();
        for p in DEMO_PLAYERS {
            // id 都在 `u32` 范围内（1/2），溢出不 panic：直接跳过。
            if let Ok(id) = u32::try_from(p.player_id) {
                players.add_player(id, p.connection_id);
            }
        }
        add(&mut c, players);

        // ⑤ GraphwarSoldierManager —— `soldier_id → owner` 那张表。
        let mut soldiers = SoldierTable::default();
        for p in DEMO_PLAYERS {
            if let Ok(owner) = u32::try_from(p.player_id) {
                for s in p.soldiers {
                    if let Ok(soldier_id) = u32::try_from(*s) {
                        soldiers.add_soldier(soldier_id, owner);
                    }
                }
            }
        }
        add(&mut c, soldiers);

        c.add_module(wiring.fresh_plane_pos(queue));
        c.add_module(wiring.fresh_game_state());
        c.add_module(wiring.fresh_functions());

        // ⑨ GraphwarTargetManager —— `id → alive` 那张表（空表，演示没有靶子）。
        add(&mut c, GraphwarTargetManager::default());

        // ⑩ GraphwarTeamManager —— `player_id → team` 那张表。
        let mut teams = TeamTable::default();
        for p in DEMO_PLAYERS {
            if let Ok(id) = u32::try_from(p.player_id) {
                let team = match p.team {
                    Team::One => crate::graphwar_team_manager::GraphwarTeam::Team1,
                    Team::Two => crate::graphwar_team_manager::GraphwarTeam::Team2,
                };
                teams.add_to_team(id, team);
            }
        }
        add(&mut c, teams);

        // ⑪ 独立探针用私有队列，运行时由 GraphwarLifeManager::new 注册三条订阅。
        add(&mut c, LifeState::default());

        c.add_module(wiring.fresh_obstacles());

        // ⑬ GraphwarTurnManager —— 直接构造原版 GraphwarTurnManager + 2 个演示玩家。
        let turns = wiring.fresh_turns();
        {
            let turns_ref = turns.borrow();
            let mut data = turns_ref.data.lock().unwrap();
            for p in DEMO_PLAYERS {
                if let Ok(player_id) = u32::try_from(p.player_id) {
                    let soldiers = p
                        .soldiers
                        .iter()
                        .filter_map(|&s| u32::try_from(s).ok())
                        .collect();
                    data.players.insert(player_id, TurnHolder { soldiers, current: 0 });
                }
            }
        }
        c.add_module(turns);

        // ⑭ GraphwarEffectManager —— 效果表（空表）。
        c.add_module(wiring.fresh_effects());

        // ⑮ GraphwarModeManager —— 三个 mode。初值照 `demo_room()` 的抓包字符串
        //    手对（`EveryUnit` / `NormalFunction` / `Timer1m`）；映射本身是 `docs/07` §5.2
        //    的判别值，不是接线逻辑（原版这三个值由 `GameInfo` 驱动）。
        add(
            &mut c,
            GraphwarModeManager::with_modes(
                AxisMode::EveryUnit,
                FunctionMode::NormalFunction,
                TimeMode::Timer1m,
            ),
        );

        // ⑯ GraphwarGraphicsManager —— 图形登记表（空表）。
        add(&mut c, GraphwarGraphicsManager::default());

        // ⑰ GraphwarEntityEffectManager —— `entity_id → effect kind` 那张表（空表）。
        add(&mut c, GraphwarEntityEffectManager::default());

        // ⑱ GraphwarComputerPlayerManager —— 电脑玩家表（空表：演示没有 bot）。
        add(&mut c, ComputerPlayers::default());

        // ⑲ FunctionHistoryRecorder —— 原版只写不删的 `Vec<FunctionData>`（1 条订阅，发 0 条）。
        c.add_module(wiring.fresh_history());

        // ⑳ GraphwarNameManager —— 名字表（空表）。
        add(&mut c, GraphwarNameManager::default());

        // ㉑ GraphwarColorManager —— 颜色表（空表）。
        add(&mut c, GraphwarColorManager::default());

        // ㉒ GraphwarRankManager —— 军衔表（空表）。
        add(&mut c, GraphwarRankManager::default());

        *wiring.container.borrow_mut() = c;
        wiring
    }

    /// 容器本体（原版 `GraphwarRootNode` 那条链的起点：`Rc<RefCell<GraphwarModuleContainer>>`）。
    pub fn container(&self) -> Rc<RefCell<GraphwarModuleContainer>> {
        Rc::clone(&self.container)
    }

    /// 容器里现在有几个模块（= `HashMap::len`，原版 `get_module` 的空表快路径就是它，§22.5）。
    pub fn len(&self) -> usize {
        self.container.borrow().len()
    }

    /// 容器是不是空的。
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// **按类型**查键在不在：这一型在容器里吗？（`TypeId` 比对，不看数量、不看名字）
    ///
    /// 判据是 `HashMap::contains_key(&TypeId::of::<M>())`——**不含** downcast。
    /// 想验"能取回来一个活的 `Rc<RefCell<M>>`"用 [`RootWiring::retrievable`]。
    pub fn has(&self, which: Wired) -> bool {
        let c = self.container.borrow();
        match which {
            Wired::TickHandler => c.contains::<GraphwarTickHandler>(),
            Wired::ClientConnectionHandler => c.contains::<ClientConnection>(),
            Wired::LocalPlayerManager => c.contains::<GraphwarLocalPlayerManager>(),
            Wired::PlayerManager => c.contains::<GraphwarPlayerManager>(),
            Wired::SoldierManager => c.contains::<SoldierTable>(),
            Wired::PlanePosManager => c.contains::<GraphwarPlanePosManager>(),
            Wired::GameStateManager => c.contains::<GraphwarGameStateManager>(),
            Wired::FunctionManager => c.contains::<GraphwarFunctionManager>(),
            Wired::TargetManager => c.contains::<GraphwarTargetManager>(),
            Wired::TeamManager => c.contains::<TeamTable>(),
            Wired::LifeManager => c.contains::<LifeState>(),
            Wired::ObstacleManager => c.contains::<GraphwarObstacleManager>(),
            Wired::TurnManager => c.contains::<GraphwarTurnManager>(),
            Wired::EffectManager => c.contains::<GraphwarEffectManager>(),
            Wired::ModeManager => c.contains::<GraphwarModeManager>(),
            Wired::GraphicsManager => c.contains::<GraphwarGraphicsManager>(),
            Wired::EntityEffectManager => c.contains::<GraphwarEntityEffectManager>(),
            Wired::ComputerPlayerManager => c.contains::<ComputerPlayers>(),
            Wired::FunctionHistoryRecorder => c.contains::<FunctionHistoryRecorder>(),
            Wired::NameManager => c.contains::<GraphwarNameManager>(),
            Wired::ColorManager => c.contains::<GraphwarColorManager>(),
            Wired::RankManager => c.contains::<GraphwarRankManager>(),
        }
    }

    /// **按类型取回**：`get_module::<M>()` 真的 downcast 成功吗？
    ///
    /// 比 [`RootWiring::has`] 强一档：它走完整的 `get_module` 路径
    /// （`hash_one` → 探测 → `Any::type_id` 比对 → `Rc::downcast`，§22.5），
    /// 所以"键在但值取不回来"这种坏情况会被它抓住。
    pub fn retrievable(&self, which: Wired) -> bool {
        let c = self.container.borrow();
        match which {
            Wired::TickHandler => c.get_module::<GraphwarTickHandler>().is_some(),
            Wired::ClientConnectionHandler => c.get_module::<ClientConnection>().is_some(),
            Wired::LocalPlayerManager => c.get_module::<GraphwarLocalPlayerManager>().is_some(),
            Wired::PlayerManager => c.get_module::<GraphwarPlayerManager>().is_some(),
            Wired::SoldierManager => c.get_module::<SoldierTable>().is_some(),
            Wired::PlanePosManager => c.get_module::<GraphwarPlanePosManager>().is_some(),
            Wired::GameStateManager => c.get_module::<GraphwarGameStateManager>().is_some(),
            Wired::FunctionManager => c.get_module::<GraphwarFunctionManager>().is_some(),
            Wired::TargetManager => c.get_module::<GraphwarTargetManager>().is_some(),
            Wired::TeamManager => c.get_module::<TeamTable>().is_some(),
            Wired::LifeManager => c.get_module::<LifeState>().is_some(),
            Wired::ObstacleManager => c.get_module::<GraphwarObstacleManager>().is_some(),
            Wired::TurnManager => c.get_module::<GraphwarTurnManager>().is_some(),
            Wired::EffectManager => c.get_module::<GraphwarEffectManager>().is_some(),
            Wired::ModeManager => c.get_module::<GraphwarModeManager>().is_some(),
            Wired::GraphicsManager => c.get_module::<GraphwarGraphicsManager>().is_some(),
            Wired::EntityEffectManager => c.get_module::<GraphwarEntityEffectManager>().is_some(),
            Wired::ComputerPlayerManager => c.get_module::<ComputerPlayers>().is_some(),
            Wired::FunctionHistoryRecorder => c.get_module::<FunctionHistoryRecorder>().is_some(),
            Wired::NameManager => c.get_module::<GraphwarNameManager>().is_some(),
            Wired::ColorManager => c.get_module::<GraphwarColorManager>().is_some(),
            Wired::RankManager => c.get_module::<GraphwarRankManager>().is_some(),
        }
    }

    /// 按**原版类型名**查（名字 → [`Wired`] → `TypeId`）。未知名字一律 `false`。
    pub fn has_name(&self, type_name: &str) -> bool {
        match Wired::from_type_name(type_name) {
            Some(which) => self.has(which),
            None => false,
        }
    }

    /// 按**原版类型名**做 downcast 式取回（[`RootWiring::retrievable`] 的名字版）。
    pub fn retrievable_name(&self, type_name: &str) -> bool {
        match Wired::from_type_name(type_name) {
            Some(which) => self.retrievable(which),
            None => false,
        }
    }

    /// 按类型查**成立**的那几个，顺序 = 注册序（判据仍是容器）。
    pub fn registered(&self) -> Vec<Wired> {
        Wired::ALL.into_iter().filter(|w| self.has(*w)).collect()
    }

    /// 注册序台账的名字（[`RootWiring::registered`] 的字符串形态）。
    pub fn registered_names(&self) -> Vec<&'static str> {
        self.registered().into_iter().map(|w| w.type_name()).collect()
    }

    /// 装配序里"容器里装的是原版模块类型本身"的几个（[`SlotKind::RealType`]，22 个）。
    ///
    /// ⚠️ **不是**档位 `assembled`；档位看 [`Wired::status`]。
    pub fn real_managers(&self) -> Vec<Wired> {
        self.registered().into_iter().filter(|w| w.kind() == SlotKind::RealType).collect()
    }

    /// 演示容器中仍用独立探针的槽（当前为 0 个）。
    pub fn stub_managers(&self) -> Vec<Wired> {
        self.registered().into_iter().filter(|w| w.kind() == SlotKind::Stub).collect()
    }

    /// `get_module::<GameStateManager>()`（原版 arm64 `0x4a0094` 那个单态化）。
    pub fn game_state(&self) -> Option<Rc<RefCell<GraphwarGameStateManager>>> {
        self.container
            .borrow()
            .get_module::<GraphwarGameStateManager>()
    }

    /// `get_module::<GraphwarTurnManager>()`（原版 arm64 `0x49fd34`）。
    pub fn turn_manager(&self) -> Option<Rc<RefCell<GraphwarTurnManager>>> {
        self.container.borrow().get_module::<GraphwarTurnManager>()
    }

    /// `get_module::<PlayerManager>()`（原版 arm64 `0x4a0244`）。
    pub fn player_manager(&self) -> Option<Rc<RefCell<GraphwarPlayerManager>>> {
        self.container.borrow().get_module::<GraphwarPlayerManager>()
    }

    /// `get_module::<SoldierManager>()`（原版 arm64 `0x4a1b94`）。
    pub fn soldier_manager(&self) -> Option<Rc<RefCell<SoldierTable>>> {
        self.container.borrow().get_module::<SoldierTable>()
    }

    /// `get_module::<TeamManager>()`（原版 arm64 `0x4a0fc4`）。
    pub fn team_manager(&self) -> Option<Rc<RefCell<TeamTable>>> {
        self.container.borrow().get_module::<TeamTable>()
    }

    /// `get_module::<ModeManager>()`（原版 arm64 `0x4a0754`）。
    pub fn mode_manager(&self) -> Option<Rc<RefCell<GraphwarModeManager>>> {
        self.container.borrow().get_module::<GraphwarModeManager>()
    }

    pub fn client_connection(&self) -> Option<Rc<RefCell<ClientConnection>>> {
        self.container.borrow().get_module::<ClientConnection>()
    }
    pub fn tick_handler(&self) -> Option<Rc<RefCell<GraphwarTickHandler>>> {
        self.container.borrow().get_module::<GraphwarTickHandler>()
    }

    /// `get_module::<LifeManager>()`（原版 arm64 `0x4a1324`）。
    pub fn life_manager(&self) -> Option<Rc<RefCell<LifeState>>> {
        self.container.borrow().get_module::<LifeState>()
    }

    /// `get_module::<TargetManager>()`（原版 arm64 `0x4a1d44`）。
    pub fn target_manager(&self) -> Option<Rc<RefCell<GraphwarTargetManager>>> {
        self.container.borrow().get_module::<GraphwarTargetManager>()
    }

    pub fn function_manager(&self) -> Option<Rc<RefCell<GraphwarFunctionManager>>> {
        self.container.borrow().get_module::<GraphwarFunctionManager>()
    }

    pub fn obstacle_manager(&self) -> Option<Rc<RefCell<GraphwarObstacleManager>>> {
        self.container.borrow().get_module::<GraphwarObstacleManager>()
    }

    pub fn plane_pos_manager(&self) -> Option<Rc<RefCell<GraphwarPlanePosManager>>> {
        self.container.borrow().get_module::<GraphwarPlanePosManager>()
    }

    // ---- 本轮（任务 40）第二批 6 个：按类型取回 ----

    /// `get_module::<GraphicsManager>()`（原版 x86 `0x46a8e0` / arm64 `0x4c115c` 那两次调用点
    /// 都在 `EntityDrawer::get_entity_{skin,face,hat}_sprite` 里，见 `docs/16` §46.3）。
    pub fn graphics_manager(&self) -> Option<Rc<RefCell<GraphwarGraphicsManager>>> {
        self.container.borrow().get_module::<GraphwarGraphicsManager>()
    }

    /// `get_module::<EffectManager>()`（原版 arm64 `0x4a10c4`）。
    pub fn effect_manager(&self) -> Option<Rc<RefCell<GraphwarEffectManager>>> {
        self.container.borrow().get_module::<GraphwarEffectManager>()
    }

    /// `get_module::<EntityEffectManager>()`（原版 arm64 `0x4a22a4`）。
    pub fn entity_effect_manager(&self) -> Option<Rc<RefCell<GraphwarEntityEffectManager>>> {
        self.container.borrow().get_module::<GraphwarEntityEffectManager>()
    }

    // ---- 任务 74：按类型取回三格（Rank / Name / LocalPlayer） ----

    /// `get_module::<RankManager>()`。构造点 `0x517690` + `call 0x454f30` @`0x517edb`。
    pub fn rank_manager(&self) -> Option<Rc<RefCell<GraphwarRankManager>>> {
        self.container.borrow().get_module::<GraphwarRankManager>()
    }

    /// `get_module::<NameManager>()`。构造点 `0x517690` + `call 0x519100` @`0x517e63`
    /// （`docs/161` §C2 新钉的 x86 `new`；`fixtures/name_to_addr.tsv` 的 4 个候选全错）。
    pub fn name_manager(&self) -> Option<Rc<RefCell<GraphwarNameManager>>> {
        self.container.borrow().get_module::<GraphwarNameManager>()
    }

    /// `get_module::<LocalPlayerManager>()`。原版 `new` **内联**在 `0x517690` 体内
    /// （`0x51792a alloc 0x58`，无独立符号）⇒ 容器里装的就是那份配置的持有者。
    pub fn local_player_manager(&self) -> Option<Rc<RefCell<GraphwarLocalPlayerManager>>> {
        self.container.borrow().get_module::<GraphwarLocalPlayerManager>()
    }

    /// `get_module::<ComputerPlayerManager>()`。构造点 `0x517690` + `call 0x47a720` @`0x517deb`。
    pub fn computer_player_manager(&self) -> Option<Rc<RefCell<ComputerPlayers>>> {
        self.container.borrow().get_module::<ComputerPlayers>()
    }

    // ---- 任务 77：按类型取回四格（Color / Soldier / Graphics / FunctionHistoryRecorder） ----

    /// `get_module::<ColorManager>()`。构造点 `0x517690` + `call 0x465620` @`0x517e9f`。
    pub fn color_manager(&self) -> Option<Rc<RefCell<GraphwarColorManager>>> {
        self.container.borrow().get_module::<GraphwarColorManager>()
    }

    /// `get_module::<FunctionHistoryRecorder>()`。构造点 `0x517690` + `call 0x3f10a0` @`0x517e27`。
    pub fn history(&self) -> Option<Rc<RefCell<FunctionHistoryRecorder>>> {
        self.container.borrow().get_module::<FunctionHistoryRecorder>()
    }

    // ---- 一次最小交互：18 个 manager 各走一遍"从容器取回 → 写 → 读回" ----

    /// 演示容器 22 槽的最小读写。只在离线装配上执行，会修改各表的固定测试记录。
    /// 重复执行应读回同样的值，返回顺序与 `client/tools/assemble_check.gd` 一致。
    /// 原版证据见各模块的指令地址和 `tools/*_oracle.py`。
    pub fn interaction_selftest(&self) -> Vec<(&'static str, String)> {
        let mut out: Vec<(&'static str, String)> = Vec::new();

        // ① LifeManager：`set_alive`(0x454b40) → `get_alive`(0x454950)
        if let Some(life) = self.life_manager() {
            let mut life = life.borrow_mut();
            life.set_alive(9001, true, None);
            out.push(("life.alive", life.get_alive(9001).map_or(2, u8::from).to_string()));
            life.set_queued_death(9001, 42);
            let due = life.handle_tick(42).len();
            out.push((
                "life.death_tick",
                life.get_death_tick(9001).map_or_else(|| "none".into(), |t| t.to_string()),
            ));
            out.push(("life.due_at_42", due.to_string()));
            let _ = life.take_death_record(9001);
            out.push((
                "life.death_tick_after",
                match life.get_death_tick(9001) {
                    Some(t) => t.to_string(),
                    None => "none".to_string(),
                },
            ));
            out.push(("life.subs", crate::graphwar_life_manager::SUBSCRIPTIONS.len().to_string()));
            let _ = life.take_outbox();
        }

        // ② TargetManager：`add_target` → `contains`；两条订阅各走一次
        if let Some(target) = self.target_manager() {
            let mut target = target.borrow_mut();
            target.add_target(9002);
            out.push(("target.contains", target.contains(9002).to_string()));
            let before = target.outbox_len();
            target.send_all_info_events();
            out.push(("target.replayed", (target.outbox_len() - before).to_string()));
            target.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9002 }));
            let removed = !target.contains(9002);
            out.push(("target.removed", removed.to_string()));
            out.push(("target.contains_after", target.contains(9002).to_string()));
            out.push(("target.subs", crate::graphwar_target_manager::SUBSCRIPTIONS.len().to_string()));
            let _ = target.take_outbox();
        }

        // ③ ObstacleManager：`add_obstacle` → `is_obstacle` → 排队销毁 → 到期挖洞
        //
        // T49：`queue_destroy_obstacle` 的键**就是实参 tick**（原版 `0x3f20fe`，体内无加法）
        // ⇒ 探针直接登记 `165`，于是 `164` 什么也不销毁、`165` 销毁 1 条。
        // 期望字符串（本函数末尾的 `expected_selftest` 与 `client/tools/assemble_check.gd`）
        // 因此**一个字都不用改**。
        if let Some(obstacle) = self.obstacle_manager() {
            {
                let mut obstacle = obstacle.borrow_mut();
                obstacle.clear_obstacles();
                obstacle.add_obstacle([0.0, 0.0], 1.0);
                out.push((
                    "obstacle.hit_after_add",
                    obstacle.is_obstacle(&[0.0, 0.0].into()).to_string(),
                ));
                out.push((
                    "obstacle.hit_far",
                    obstacle.is_obstacle(&[20.0, 12.0].into()).to_string(),
                ));
                obstacle.queue_destroy_obstacle([0.0, 0.0], 1.0, 165);
                out.push((
                    "obstacle.pending",
                    obstacle.pending_destroy.len().to_string(),
                ));
            }
            self.pump_session();
            for (key, current_tick) in [("obstacle.due_164", 164), ("obstacle.due_165", 165)] {
                self.session_queue()
                    .borrow_mut()
                    .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick }));
                let due = self
                    .pump_session()
                    .into_iter()
                    .filter(|e| matches!(e, GraphwarEvent::DestroyObstacle(_)))
                    .count();
                out.push((key, due.to_string()));
            }
            out.push((
                "obstacle.hit_after_destroy",
                obstacle.borrow().is_obstacle(&[0.0, 0.0].into()).to_string(),
            ));
            out.push(("obstacle.subs", (Rc::weak_count(&obstacle) - 1).to_string()));
        }

        if let Some(function) = self.function_manager() {
            {
                let mut f = function.borrow_mut();
                f.set_function(9003, "x", Some("x"));
                out.push((
                    "function.text",
                    f.get_function_text(9003).unwrap_or_default(),
                ));
                f.set_function_active_tick(9003, Some(100));
                out.push((
                    "function.active_tick",
                    f.get_function_active_tick(9003).unwrap().to_string(),
                ));
                out.push((
                    "function.without_points",
                    f.get_active_functions_on_tick(101)
                        .contains(&9003)
                        .to_string(),
                ));
                f.set_function_points(9003, Some(vec![(0.0, 0.0).into(), (1.0, 1.0).into()]));
                for (key, tick) in [
                    ("function.active_at_101", 101),
                    ("function.active_at_100", 100),
                    ("function.active_at_200", 200),
                ] {
                    out.push((
                        key,
                        u8::from(f.get_active_functions_on_tick(tick).contains(&9003)).to_string(),
                    ));
                }
            }
            out.push(("function.subs", (Rc::weak_count(&function) - 1).to_string()));
            let published = self
                .pump_session()
                .iter()
                .map(|e| e.wire_tag().to_string())
                .collect::<Vec<_>>();
            out.push(("function.published", published.join(",")));
        }

        if let Some(tick) = self.tick_handler() {
            let before = tick.borrow().current_tick;
            tick.borrow_mut().tick();
            let now = tick.borrow().current_tick;
            out.push(("tick.delta", now.wrapping_sub(before).to_string()));
            out.push((
                "tick.event_tag",
                self.pump_session()[0].wire_tag().to_string(),
            ));
            out.push((
                "tick.at_500ms",
                crate::_scaffold::server::tick_at(0, 0, 500).to_string(),
            ));
            out.push(("tick.subs", (Rc::weak_count(&tick) - 1).to_string()));
        }

        // 离线探针只注入线程结果。时钟和连接回调仍走本局的处理器。
        if let Some(connection) = self.client_connection() {
            let count = Rc::weak_count(&connection) - 1;
            out.push(("connection.subs", count.to_string()));
            let saved = {
                let mut c = connection.borrow_mut();
                let saved = (
                    c.connection_id,
                    c.latched,
                    c.get_connection_state(),
                );
                *c.state.lock().unwrap() = ConnectionState::Connected;
                c.latched = false;
                saved
            };
            for (key, current_tick) in [("connection.first", 1), ("connection.repeat", 2)] {
                self.session_queue()
                    .borrow_mut()
                    .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick }));
                let sent = self
                    .pump_session()
                    .iter()
                    .filter(|e| matches!(e, GraphwarEvent::NewConnectionRequest(_)))
                    .count();
                out.push((key, sent.to_string()));
            }
            self.session_queue()
                .borrow_mut()
                .add_event(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 92 }));
            let events = self.pump_session();
            let mut c = connection.borrow_mut();
            out.push(("connection.id", c.connection_id.unwrap().to_string()));
            out.push((
                "connection.sync",
                events
                    .iter()
                    .any(|e| matches!(e, GraphwarEvent::TickRequest(ge::TickRequestEvent {})))
                    .to_string(),
            ));
            c.disconnect();
            out.push((
                "connection.state",
                c.get_connection_state().as_u8().to_string(),
            ));
            (c.connection_id, c.latched) = (saved.0, saved.1);
            *c.state.lock().unwrap() = saved.2;
        }

        if let Some(turn) = self.turn_manager() {
            self.pump_session();
            let saved = {
                let t = turn.borrow();
                let mut data = t.data.lock().unwrap();
                let saved = (
                    data.order.clone(),
                    data.current,
                    data.mode,
                    data.timer_on,
                    data.end_of_turn_tick,
                );
                data.mode = TurnMode::SequentialTurns;
                data.order = vec![9021];
                data.current = 0;
                data.players.insert(
                    9021,
                    TurnHolder {
                        soldiers: vec![9022, 9023],
                        current: 0,
                    },
                );
                saved
            };
            if let Some(life) = self.life_manager() {
                let mut l = life.borrow_mut();
                l.set_alive(9022, true, None);
                l.set_alive(9023, true, None);
                let _ = l.take_outbox();
            }
            turn.borrow_mut().next_turn();
            let events = self.pump_session();
            let soldier = events.iter().find_map(|ev| match ev {
                GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                    player_id: 9021,
                    soldier_id,
                }) => Some(*soldier_id),
                _ => None,
            });
            let emitted_tags = events
                .iter()
                .map(|ev| ev.wire_tag().to_string())
                .collect::<Vec<_>>()
                .join(",");
            out.push((
                "turn.soldier",
                match soldier {
                    Some(s) => s.to_string(),
                    None => "none".to_string(),
                },
            ));
            out.push(("turn.on_turn", turn.borrow().is_on_turn(9023).to_string()));
            out.push(("turn.emitted", emitted_tags));
            out.push(("turn.subs", (Rc::weak_count(&turn) - 1).to_string()));
            let was_present = turn.borrow().data.lock().unwrap().players.contains_key(&9021);
            turn.borrow_mut()
                .handle_entity_removed_event(&GraphwarEvent::EntityRemoved(
                    ge::EntityRemovedEvent { entity_id: 9021 },
                ));
            let present_after = turn.borrow().data.lock().unwrap().players.contains_key(&9021);
            out.push(("turn.removed", (was_present && !present_after).to_string()));
            out.push(("turn.present_after", present_after.to_string()));
            {
                let t = turn.borrow();
                let mut data = t.data.lock().unwrap();
                (
                    data.order,
                    data.current,
                    data.mode,
                    data.timer_on,
                    data.end_of_turn_tick,
                ) = saved;
            }
            if let Some(life) = self.life_manager() {
                let mut l = life.borrow_mut();
                l.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(
                    ge::EntityRemovedEvent { entity_id: 9022 },
                ));
                l.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(
                    ge::EntityRemovedEvent { entity_id: 9023 },
                ));
                let _ = l.take_outbox();
            }
            self.pump_session();
        }

        // ⑦ PlayerManager：`add_player` → `connection_of` 读回；级联一条 `ConnectionRemoved`(6)
        if let Some(player) = self.player_manager() {
            let mut player = player.borrow_mut();
            let _ = player.take_outbox();
            player.add_player(9024, 9025);
            out.push((
                "player.conn",
                match player.get_player_connection_id(9024) {
                    Some(c) => c.to_string(),
                    None => "none".to_string(),
                },
            ));
            out.push(("player.emitted", player.outbox_len().to_string()));
            out.push((
                "player.subs",
                re_meta::graphwar_player_manager::SUBSCRIPTIONS
                    .len()
                    .to_string(),
            ));
            // 整表重播：演示数据 2 人 + 这一条 = 3 条
            let before = player.outbox_len();
            player.send_all_info_events();
            let replayed = player.outbox_len() - before;
            out.push(("player.replayed", replayed.to_string()));
            let before = player.outbox_len();
            player.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9024 }));
            out.push(("player.cascade", (player.outbox_len() > before).to_string()));
            out.push(("player.outbox", player.outbox_len().to_string()));
            let _ = player.take_outbox();
        }

        // ⑧ TeamManager：`add_to_team` → `get_team` 读回；`pick_team`(0x3c1b40) 的分队规则
        if let Some(team) = self.team_manager() {
            let mut team = team.borrow_mut();
            let _ = team.take_outbox();
            team.add_to_team(9026, GraphwarTeam::Team2);
            out.push((
                "team.added",
                match team.get_team(9026) {
                    Some(t) => match t {
                        GraphwarTeam::Team1 => "Team1".to_string(),
                        GraphwarTeam::Team2 => "Team2".to_string(),
                    },
                    None => "none".to_string(),
                },
            ));
            let (t1, t2) = team.counts();
            out.push(("team.counts", format!("{t1},{t2}")));
            out.push((
                "team.pick",
                match team.get_most_empty_team() {
                    GraphwarTeam::Team1 => "Team1".to_string(),
                    GraphwarTeam::Team2 => "Team2".to_string(),
                },
            ));
            out.push(("team.subs", re_meta::graphwar_team_manager::SUBSCRIBED_EVENTS.len().to_string()));
            let before = team.event_queue.borrow().len();
            team.send_all_info_events(&GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 0 }));
            let replayed = team.event_queue.borrow().len() - before;
            out.push(("team.replayed", replayed.to_string()));
            let before = team.event_queue.borrow().len();
            team.remove_from_team(9026);
            out.push(("team.removed", (team.event_queue.borrow().len() - before).to_string()));
            out.push(("team.outbox", team.event_queue.borrow().len().to_string()));
            let _ = team.take_outbox();
        }

        // ⑨ ModeManager：`set_axis_mode`(0x497dc8) 落值 + 发 `AxisModeInfo`(45)；末尾复位
        if let Some(mode) = self.mode_manager() {
            let mut mode = mode.borrow_mut();
            mode.event_queue.borrow_mut().clear();
            let before = mode.axis_mode;
            mode.set_axis_mode(AxisMode::EveryFive);
            out.push(("mode.axis", (mode.axis_mode as u8).to_string()));
            let count = mode.event_queue.borrow().len();
            mode.send_all_info_events();
            let replayed = mode.event_queue.borrow().len() - count;
            out.push(("mode.replayed", replayed.to_string()));
            // 复位：这一条没有副作用，第二次调用读到的还是同一串
            mode.set_axis_mode(before);
            out.push(("mode.restored", (mode.axis_mode == before).to_string()));
            out.push(("mode.outbox", mode.event_queue.borrow().len().to_string()));
            out.push(("mode.subs", crate::graphwar_mode_manager::SUBSCRIBED_EVENTS.len().to_string()));
            mode.event_queue.borrow_mut().clear();
        }

        // ⑩ EntityEffectManager：出生登记 → 死亡结算读回同一格（`f2f9b437` 那条）
        if let Some(entity_effect) = self.entity_effect_manager() {
            let mut e = entity_effect.borrow_mut();
            let _ = e.take_outbox();
            e.register_soldier(9027, None);
            out.push((
                "entity_effect.kind",
                match e.get(9027) {
                    Some(t) => t.code().to_string(),
                    None => "none".to_string(),
                },
            ));
            out.push(("entity_effect.emitted", e.outbox_len().to_string()));
            out.push(("entity_effect.subs", re_meta::graphwar_entity_effect_manager::SUBSCRIPTIONS.len().to_string()));
            let before = e.outbox_len();
            e.send_all_info_events();
            out.push(("entity_effect.replayed", (e.outbox_len() - before).to_string()));
            e.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9027 }));
            let removed = e.get(9027).is_none();
            out.push(("entity_effect.removed", removed.to_string()));
            out.push(("entity_effect.after", e.get(9027).is_none().to_string()));
            out.push(("entity_effect.outbox", e.outbox_len().to_string()));
            let _ = e.take_outbox();
        }

        // ⑪ EffectManager：`add_effect` → `EffectInfo`(44)；`tick_event` 到期回收（不发声）
        if let (Some(effect), Some(tick)) = (self.effect_manager(), self.tick_handler()) {
            self.pump_session();
            effect.borrow_mut().add_effect(9028, [3.0, -4.0], EffectType::Explosion, 1000);
            let kind = effect.borrow().get_effect(9028).map(|d| d.effect_type.code());
            out.push(("effect.kind", kind.map_or_else(|| "none".into(), |k| k.to_string())));
            out.push(("effect.emitted", self.session_queue().borrow().len().to_string()));
            let mut handler = GraphwarEventHandler::default();
            let _effect = GraphwarEffectManager::new(
                &mut handler, Default::default(), Default::default(),
            );
            out.push(("effect.subs", handler.subscribers().len().to_string()));
            let saved = tick.borrow().current_tick;
            for (label, now) in [("effect.due_early", 4599), ("effect.due_at", 4600)] {
                let before = effect.borrow().len();
                tick.borrow_mut().current_tick = now;
                effect.borrow_mut().tick();
                out.push((label, (before - effect.borrow().len()).to_string()));
            }
            tick.borrow_mut().current_tick = saved;
            out.push(("effect.gone", effect.borrow().get_effect(9028).is_none().to_string()));
            out.push(("effect.outbox", self.session_queue().borrow().len().to_string()));
            self.pump_session();
        }

        // ⑫ PlanePosManager（任务 36）：`set_position`(0x3c64c0) → `get_position`(0x3c62b0)
        //     → `get_all_positions`(0x3c66a0) → `send_all_info_events`(0x3c6a10)
        //     → `handle_entity_removed_event`(0x3c6b40) 把那一格删掉（回到空表 ⇒ 幂等）。
        //
        // 原版这 4 个数据方法都先拿 `Arc<Mutex<GraphwarPlanePosData>>` 的锁（`+0x10`），
        // 值是 24 字节；发的事件是 `PosInfo`(26)，认的是 `EntityRemoved`(14)。
        // 逐指令证据见 `src/graphwar_plane_pos_manager.rs` 文件头（`docs/16` §44）。
        if let Some(slot) = self.plane_pos_manager() {
            let mut manager = slot.borrow_mut();
            let queue = Rc::clone(&manager.event_queue);
            // 干净起点（上一次调用末尾也清过 ⇒ 连调两次返回同一串）
            let _ = queue.borrow_mut().drain_tags();
            out.push(("plane_pos.empty", manager.get_all_positions().is_empty().to_string()));
            manager.set_position(9029, [1.5, -2.5, 0.5].into());
            out.push((
                "plane_pos.position",
                match manager.get_position(9029) {
                    Some(p) => format!("{},{},{}", p.pos_x, p.pos_y, p.radius),
                    None => "none".to_string(),
                },
            ));
            // 发方向：读到的 tag 必须就是原版那条 `PosInfo`(26)
            let drained = queue.borrow_mut().drain_tags();
            out.push((
                "plane_pos.tag",
                (drained.last().map(|ev| ev.wire_tag()) == Some(POS_INFO_EVENT_TAG)).to_string(),
            ));
            out.push(("plane_pos.emitted", drained.len().to_string()));
            out.push(("plane_pos.all", manager.get_all_positions().len().to_string()));
            manager.send_all_info_events();
            out.push(("plane_pos.replayed", queue.borrow().len().to_string()));
            let was_present = manager.get_position(9029).is_some();
            manager.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9029 }));
            out.push(("plane_pos.removed", (was_present && manager.get_position(9029).is_none()).to_string()));
            out.push(("plane_pos.after", manager.get_position(9029).is_none().to_string()));
            out.push(("plane_pos.subs", SUBSCRIBED.len().to_string()));
            let _ = queue.borrow_mut().drain_tags();
        }

        // ⑬ RankManager（任务 74）：`set_rank`(0x455090) → `rank_of` → 发 (67) → 整表重播
        //     → `handle_entity_removed_event`(0x454e80，**不发**) 删掉（回到空表 ⇒ 幂等）。
        if let Some(rank) = self.rank_manager() {
            let mut m = rank.borrow_mut();
            m.set_rank(9011, Some(3));
            out.push((
                "rank.rank_of",
                match m.get_rank(9011) {
                    Some(v) => v.to_string(),
                    None => "none".to_string(),
                },
            ));
            let before = m.outbox_len();
            m.send_all_info_events();
            let entries = m.event_queue.borrow_mut().drain_entries();
            if let Some(GraphwarEvent::RankInfo(ge::RankInfoEvent { entity_id, rank })) = entries.first() {
                out.push(("rank.triple", format!("{},{},{}", u8::from(rank.is_some()), rank.unwrap_or_default(), entity_id)));
            }
            out.push(("rank.emitted", before.to_string()));
            out.push(("rank.replayed", (entries.len() - before).to_string()));
            if let Some(GraphwarEvent::RankInfo(ge::RankInfoEvent { rank, .. })) = entries.get(before) {
                out.push(("rank.replay_flag", u8::from(rank.is_some()).to_string()));
            }
            out.push(("rank.outbox_after_replay", entries.len().to_string()));
            let present = m.get_rank(9011).is_some();
            m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9011 }));
            out.push(("rank.removed", (present && m.get_rank(9011).is_none()).to_string()));
            out.push(("rank.present_after", m.get_rank(9011).is_some().to_string()));
            out.push((
                "rank.subs",
                re_meta::graphwar_rank_manager::SUBSCRIPTIONS.len().to_string(),
            ));
            let _ = m.take_outbox();
        }

        // ⑭ NameManager（任务 74）：`set_name`(0x519350) → `name_of` → 发 (60) → 整表重播
        //     → `handle_entity_removed_event`(0x519030，**不发**) 删掉（回到空表 ⇒ 幂等）。
        if let Some(name) = self.name_manager() {
            let mut m = name.borrow_mut();
            m.set_name(9012, "gw2".into());
            out.push((
                "name.name_of",
                m.get_name(9012).unwrap_or_else(|| "none".to_string()),
            ));
            let emitted = m.outbox_len();
            m.send_all_info_events();
            let after = m.outbox_len();
            let Some(GraphwarEvent::NameInfo(ge::NameInfoEvent { entity_id, name })) = m.event_queue.borrow_mut().get_event() else {
                panic!("expected queued NameInfo");
            };
            out.push(("name.event", format!("{name},{entity_id}")));
            out.push(("name.emitted", emitted.to_string()));
            out.push(("name.replayed", (after - emitted).to_string()));
            out.push(("name.outbox_after_replay", after.to_string()));
            let present = m.get_name(9012).is_some();
            m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9012 }));
            out.push(("name.removed", (present && m.get_name(9012).is_none()).to_string()));
            out.push(("name.present_after", m.get_name(9012).is_some().to_string()));
            out.push((
                "name.subs",
                re_meta::graphwar_name_manager::SUBSCRIPTIONS.len().to_string(),
            ));
            let _ = m.take_outbox();
        }

        // ⑮ LocalPlayerManager（任务 74）：`handle_connected_to_server`(0x51a570) 发 (8)；
        //     首次 `handle_player_info`(0x519f40) 连发 59/50/52/54/66；
        //     第二次一条都不发；`handle_entity_removed_event`(0x51a610) 走 `Vec::retain`。
        //
        // ⚠️ 末尾把连接号和玩家列表复位到初始状态——
        // 原版没有这个操作，这是探针的幂等口（`docs/16` §54.5 记了这条差异）。
        if let Some(local) = self.local_player_manager() {
            let mut m = local.borrow_mut();
            let info = |player_id| GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent { player_id, connection_id: 9030 });
            m.standalone_player_info(&info(9013), || None);
            out.push(("local_player.before_connect", m.outbox_len().to_string()));
            m.handle_connected_to_server(&GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 9030 }));
            out.push(("local_player.connected", m.is_connected().to_string()));
            out.push(("local_player.conn", m.connection_id.unwrap().to_string()));
            out.push(("local_player.emitted_connect", m.outbox_len().to_string()));
            m.standalone_player_info(&info(9013), || Some(4));
            let requests = m.take_requests();
            let tags: Vec<String> = requests.iter().skip(1).map(|r| (r.event() as u16).to_string()).collect();
            out.push(("local_player.tags", tags.join(",")));
            out.push((
                "local_player.rank_req",
                match requests.last() {
                    Some(GraphwarEvent::RankRequest(ge::RankRequestEvent { entity_id, rank: Some(level) })) =>
                        format!("1,{level},{entity_id}"),
                    _ => "none".to_string(),
                },
            ));
            out.push(("local_player.emitted_requests", requests.len().to_string()));
            m.standalone_player_info(&info(9014), || Some(4));
            out.push(("local_player.second", m.outbox_len().to_string()));
            out.push(("local_player.ids", m.player_ids.len().to_string()));
            let before = m.player_ids.len();
            m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9013 }));
            out.push(("local_player.removed", (before - m.player_ids.len()).to_string()));
            out.push(("local_player.ids_after", m.player_ids.len().to_string()));
            out.push((
                "local_player.subs",
                re_meta::graphwar_local_player_manager::SUBSCRIPTIONS.len().to_string(),
            ));
            let _ = m.take_requests();
            // 复位（幂等口，见上面的 ⚠️）
            m.player_ids.clear();
            m.connection_id = None;
        }

        // ⑯ ColorManager（任务 77）：`add_team_color`(0x464d10) 发 (61) → `color_of` 读回
        //     → 整表重播 → `handle_entity_removed_event`(0x465570，**不发**) 删掉（幂等）。
        //
        // `SeqRng` 固定序列 ⇒ 起点 = `0 % 6 = 0` ⇒ Team1[0] = (186,42,32)；不碰真 `rand` 流
        // （原版用线程局部 ChaCha，本层只验"判定规则"，模块文档 §6 已登记这条差异）。
        if let Some(color) = self.color_manager() {
            let mut m = color.borrow_mut();
            let mut rng = re_meta::graphwar_color_manager::SeqRng::new(vec![0], vec![0]);
            m.add_team_color_with_rng(9041, crate::graphwar_color_manager::TEAM1_KEY, &mut rng);
            let rgb = |c: crate::graphwar_color_manager::GraphwarColor| format!("{},{},{}", c.r, c.g, c.b);
            out.push(("color.rgb", rgb(m.used[&9041])));
            out.push((
                "color.read_back",
                match m.get_color(9041).copied() {
                    Some(c) => rgb(c),
                    None => "none".to_string(),
                },
            ));
            out.push(("color.emitted", m.outbox_len().to_string()));
            let before = m.outbox_len();
            m.send_all_info_events();
            out.push(("color.replayed", (m.outbox_len() - before).to_string()));
            out.push(("color.outbox_after_replay", m.outbox_len().to_string()));
            let present = m.get_color(9041).is_some();
            m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9041 }));
            out.push(("color.removed", (present && m.get_color(9041).is_none()).to_string()));
            out.push(("color.present_after", m.get_color(9041).is_some().to_string()));
            out.push(("color.subs", re_meta::graphwar_color_manager::SUBSCRIPTIONS.len().to_string()));
            let _ = m.take_outbox();
        }

        // ⑰ SoldierManager（任务 77）：`add_soldier` 发 (15) → `owner_of` 读回 → 整表重播
        //     → `handle_entity_removed_event`(0x4556d0) 级联发 (14)。
        //
        // 幂等：固定 id 9042/9043，`add_soldier` 对同一键是**覆盖**（表长不变），
        // 起手/末尾都把发件箱取空（容器里 3 条 demo 士兵的 `add_soldier` 事件也在这里清掉）。
        if let Some(soldier) = self.soldier_manager() {
            let mut m = soldier.borrow_mut();
            let _ = m.take_outbox();
            m.add_soldier(9042, 9043);
            out.push((
                "soldier.owner",
                match m.get_soldier_owner(9042) {
                    Some(v) => v.to_string(),
                    None => "none".to_string(),
                },
            ));
            out.push(("soldier.emitted_add", m.outbox_len().to_string()));
            out.push(("soldier.rows", m.len().to_string()));
            let _ = m.take_outbox();
            m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9043 }));
            out.push(("soldier.cascade", m.outbox_len().to_string()));
            out.push((
                "soldier.cascade_tag",
                m.take_outbox()
                    .first()
                    .map(|e| (e.tag() & 0xff) as u16)
                    .unwrap_or(u16::MAX)
                    .to_string(),
            ));
            m.send_all_info_events();
            out.push(("soldier.replayed", m.outbox_len().to_string()));
            out.push((
                "soldier.subs",
                crate::graphwar_soldier_manager::SUBSCRIBED_EVENTS
                    .len()
                    .to_string(),
            ));
            let _ = m.take_outbox();
        }

        // ⑱ GraphicsManager（任务 77）：三个 setter（51/53/55）→ 读回 → 整表重播
        //     → `handle_entity_removed_event`(0x469220，**不发**) 三张表各删一次。
        if let Some(graphics) = self.graphics_manager() {
            let mut m = graphics.borrow_mut();
            let _ = m.take_outbox();
            m.set_skin_graphics(9044, "yellow".to_owned());
            m.set_face_graphics(9044, "smile".to_owned());
            m.set_hat_graphics(9044, "cap".to_owned());
            out.push((
                "graphics.skin",
                match m.get_skin_graphics(9044) {
                    Some(v) => v.clone(),
                    None => "none".to_string(),
                },
            ));
            out.push(("graphics.emitted", m.outbox_len().to_string()));
            let before = m.outbox_len();
            m.send_all_info_events();
            let after = m.outbox_len();
            let tags: Vec<_> = m.take_outbox().into_iter().skip(before)
                .map(|event| event.wire_tag().to_string()).collect();
            out.push(("graphics.tags", tags.join(",")));
            out.push(("graphics.replayed", tags.len().to_string()));
            out.push(("graphics.outbox_after_replay", after.to_string()));
            let count = |m: &GraphwarGraphicsManager| m.skins.len() + m.faces.len() + m.hats.len();
            let n = count(&m);
            m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9044 }));
            out.push(("graphics.removed", (n - count(&m)).to_string()));
            out.push((
                "graphics.present_after",
                (m.get_skin_graphics(9044).is_some()
                    || m.get_face_graphics(9044).is_some()
                    || m.get_hat_graphics(9044).is_some()).to_string(),
            ));
            out.push(("graphics.outbox_after_remove", m.outbox_len().to_string()));
            out.push((
                "graphics.subs",
                re_meta::graphwar_graphics_manager::SUBSCRIPTIONS.len().to_string(),
            ));
            let _ = m.take_outbox();
        }

        // ⑲ FunctionHistoryRecorder（任务 77）：三道闸（tag 35 / None 文本 / 入库）经真实
        //     `DemoSession` 事件泵走一遍，**发 0 条**（`0x3f0e40` 体内零 add_event）。
        //
        // 幂等：末尾清空演示条并撤销临时士兵归属（原版这条 Vec 只写不删，见模块文档）。
        if let Some(history) = self.history() {
            history.borrow_mut().entries.clear();
            self.pump_session();
            if let Some(soldier) = self.soldier_manager() {
                let mut s = soldier.borrow_mut();
                s.add_soldier(9045, 0x00ff_0000);
                let _ = s.take_outbox();
            }
            // ① 合法 tag 35（function_info_event）且 corrected_function = Some("x") ⇒ 入表
            self.session_queue()
                .borrow_mut()
                .add_event(GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
                    owner_id: 9045,
                    function: "x".to_string(),
                    corrected_function: Some("x".to_string()),
                }));
            let pumped_ok = self.pump_session().len();
            let recorded = history.borrow().entries().len() == 1;
            out.push(("history.recorded", recorded.to_string()));
            out.push(("history.len", history.borrow().entries().len().to_string()));
            out.push((
                "history.first",
                match history.borrow().entries().first() {
                    Some(e) => format!("{},{:#08x},{}", e.text, e.player_id, e.soldier_id),
                    None => "none".to_string(),
                },
            ));
            // ② 错 tag：tag 33（function_fire_event）不在订阅表里 ⇒ 不记录
            self.session_queue()
                .borrow_mut()
                .add_event(GraphwarEvent::FunctionFire(ge::FunctionFireEvent {
                    soldier_id: 9045,
                }));
            let pumped_wrong = self.pump_session().len();
            out.push((
                "history.wrong_tag",
                (history.borrow().entries().len() > 1).to_string(),
            ));
            // ③ tag 35 但 corrected_function = None ⇒ 被门挡住，不记录
            self.session_queue()
                .borrow_mut()
                .add_event(GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
                    owner_id: 9045,
                    function: "x".to_string(),
                    corrected_function: None,
                }));
            let pumped_none = self.pump_session().len();
            out.push((
                "history.none_text",
                (history.borrow().entries().len() > 1).to_string(),
            ));
            out.push((
                "history.len_after_rejected",
                history.borrow().entries().len().to_string(),
            ));
            let emitted = (pumped_ok - 1) + (pumped_wrong - 1) + (pumped_none - 1);
            out.push(("history.emitted", emitted.to_string()));
            out.push(("history.subs", (Rc::weak_count(&history) - 1).to_string()));
            history.borrow_mut().entries.clear();
            if let Some(soldier) = self.soldier_manager() {
                let mut s = soldier.borrow_mut();
                s.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(
                    ge::EntityRemovedEvent {
                        entity_id: 0x00ff_0000,
                    },
                ));
                let _ = s.take_outbox();
            }
        }

        // ⑳ ComputerPlayerManager（任务 79）：建档发 5 条身份请求（59/50/52/54/66）→
        //     `state` 时间线 **3 →(turn_info 过门 + spawn) 1 →(handle_tick) 3** → erase。
        //     写入点：`0x478fe3`（建档 3）/ `0x479dfa`（spawn 后 1）/ `0x47864f`（tick 收尾 3）。
        //     幂等：固定 key 9046，末尾 erase。
        if let Some(cpm) = self.computer_player_manager() {
            let mut m = cpm.borrow_mut();
            let profile =
                crate::_scaffold::re_meta::graphwar_computer_player_manager::BotProfile::new(1000, 0);
            let events =
                crate::_scaffold::re_meta::graphwar_computer_player_manager::add_computer_player_events(9046, &profile);
            out.push((
                "computer.tags",
                events
                    .iter()
                    .map(|e| e.discriminant().to_string())
                    .collect::<Vec<_>>()
                    .join(","),
            ));
            m.add_with_name_word(
                crate::graphwar_computer_player_manager::NewBot::from_level(9046, 1000), 0,
            );
            let (level, limit) = match m.get(9046) {
                Some(b) => (b.params.level, b.params.limit),
                None => (0, 0),
            };
            out.push(("computer.level", level.to_string()));
            out.push(("computer.limit", limit.to_string()));
            out.push((
                "computer.state_add",
                m.get(9046).map(|b| b.state()).unwrap_or(-1).to_string(),
            ));
            let turn = crate::graphwar_computer_player_manager::TurnInfo {
                player_id: 9046,
                soldier_id: 9050,
            };
            out.push((
                "computer.think",
                if m.start_turn(turn, |sender, _, _, _| {
                    use crate::graphwar_function_evolutionator::FunctionResult;
                    sender.send(vec![FunctionResult::new(vec![crate::Token::constant(0.)])]).unwrap();
                    None
                }) {
                    format!("{},{},{}", turn.player_id, turn.soldier_id, limit)
                } else {
                    "none".to_string()
                },
            ));
            out.push((
                "computer.state_spawn",
                m.get(9046).map(|b| b.state()).unwrap_or(-1).to_string(),
            ));
            out.push((
                "computer.blocked_while_running",
                (!m.start_turn(turn, |_,_,_,_| unreachable!())).to_string(),
            ));
            let before = m.ready_count();
            m.handle_tick(&GraphwarEvent::Tick(ge::TickEvent { current_tick: 1 }));
            out.push(("computer.reset", (m.ready_count() - before).to_string()));
            out.push((
                "computer.state_after_tick",
                m.get(9046).map(|b| b.state()).unwrap_or(-1).to_string(),
            ));
            let present = m.is_computer_player(9046);
            m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9046 }));
            out.push(("computer.removed", (present && !m.is_computer_player(9046)).to_string()));
        }

        // 与客户端共用构造器。只向第 7 槽的演示队列投递空闲 tick。
        if let Some(game) = self.game_state() {
            use crate::graphwar_event::GraphwarEvent;
            let DemoSession { handler, queue } = &mut *self.session.borrow_mut();
            out.push(("game_state.subs", (Rc::weak_count(&game) - 1).to_string()));
            queue
                .borrow_mut()
                .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 0 }));
            let delivered = handler.process_observed();
            out.push((
                "game_state.due",
                game.borrow().pending_tick_triggers.len().to_string(),
            ));
            out.push((
                "game_state.delivered_tag",
                delivered[0].wire_tag().to_string(),
            ));
            out.push(("game_state.outbox", queue.borrow().len().to_string()));
            game.borrow_mut().set_turn_count(7);
            let published = queue.borrow_mut().drain_tags();
            out.push((
                "game_state.publish_tag",
                published[0].wire_tag().to_string(),
            ));
            out.push((
                "game_state.turn_count",
                game.borrow().turn_count.to_string(),
            ));
            game.borrow_mut().set_turn_count(0);
            queue.borrow_mut().drain_tags();

            // 用独立客户端的队列观察七个回调中的五个，不修改演示房间。
            use crate::_scaffold::turnstate::GameState;
            let client = crate::graphwar_game_client::GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
            let gsm = client.get_module::<GraphwarGameStateManager>();
            let mut g = gsm.borrow_mut();
            let tags = |evs: &[Event]| {
                evs.iter().map(|e| e.wire_tag().to_string()).collect::<Vec<_>>().join(",")
            };
            let drain = || client.event_queue.borrow_mut().drain_tags();
            drain();
            g.state = GameState::Setup;
            g.handle_new_connection_event(&GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 5 }));
            out.push(("game_state.new_connection", tags(&drain())));
            g.lock = true;
            g.handle_new_connection_event(&GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 6 }));
            out.push(("game_state.new_connection_locked", tags(&drain())));
            g.lock = false;
            g.pending_fire = vec![9046];
            g.state = GameState::CalculatingResults;
            g.handle_function_points(&GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
                owner_id: 9046, start_x: 0., start_y: 0., end_x: 0.,
            }));
            out.push(("game_state.function_points", tags(&drain())));
            g.state = GameState::WaitingForFunctions;
            g.is_server = true;
            let verdict = g.register_skip_vote(5, "-skip");
            out.push(("game_state.skip_vote", format!("{verdict:?}")));
            let pm = client.get_module::<GraphwarPlayerManager>();
            pm.borrow_mut().add_player(1, 5);
            pm.borrow_mut().add_player(2, 7);
            drain();
            g.state = GameState::SynchronizingResults;
            g.handle_connection_removed_event(&GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                connection_id: 5, reason: None,
            }));
            let events = drain();
            out.push((
                "game_state.connection_removed",
                format!("{}|settle={}", tags(&events), g.state == GameState::ExecutingResults),
            ));
        }

        out
    }

    /// [`RootWiring::interaction_selftest`] 的字符串形态（`"名字=值"`，给 GDScript 看）。
    pub fn interaction_selftest_strings(&self) -> Vec<String> {
        self.interaction_selftest().into_iter().map(|(name, value)| format!("{name}={value}")).collect()
    }
}

// ---------------------------------------------------------------------------
// 5b. 调试通道。使用同一份 GraphwarEventHandler 与共享队列。
// ---------------------------------------------------------------------------
//
// # 原版是什么（逐环节地址见 `docs/16-client.md` §46）
//
// ```text
// 生产  GraphwarPlanePosManager::set_position      x86 0x3c64c0 / arm64 0x3b8160
//         └─ GraphwarEventQueue::add_event(PosInfo=26)
//                                     x86 0x3d3530（经 0x3c65ad / GOT 0x9bac80）
// 派发  GraphwarEventHandler::process_events       arm64 0x486970
//         └─ 由 GraphwarGameClient::process（arm64 符号）逐帧调
// 订阅  EntityDrawer::ready                        x86 0x4b4130 / arm64 0x4bab44
//         └─ GraphwarBackend::subscribe_to_event    x86 0x514b40 / arm64 0x406e80
//              → GraphwarEventHandler::subscribe_to_event  arm64 0x486bc8
// 消费  EntityDrawer::process / ::draw             x86 0x4b4b60 / 0x4b2890
//         └─ 直接读 GraphwarPlanePosManager 的位置表（**不是**事件载荷）
// ```
//
// ⇒ 两条链路的六条订阅里，**闭包只做一件事**：`[EntityDrawer + 0x108] = 1`
// （x86 `0x4b4990` / arm64 `0x4bb378`，六条订阅共用同一份代码，`0x4b4a13` 那句 `strb`）。
// 数据本身是 `process`/`draw` **拉**出来的。所以本层的替身也必须照这个形状做：
// **事件只置脏 → 消费者自己回表里拉**。
//
// # 我方这一层替身（**scaffold**，原版没有这个类型）
//
// * `GraphwarEventHandler` 在 `src/` 里**没有实现**（22 个槽里也没有它）⇒ 本层用一个
//   "名字 → 订阅计数" 的表代替它的订阅面；
// * 原版事件要走一圈 socket（连接处理器 → 对端 → `handle_*_remote_event` → `process_events`），
//   本层没有网络 ⇒ [`KernelBus::pump`] 把**出站队列**里的事件**直接回灌**给本地订阅者
//   （标 `我方接线`：省掉的是那圈 socket，两端的方法都是真的）。
// * 那唯一一条 `Rc<RefCell<GraphwarEventQueue>>` 由 [`RootWiring::assemble_demo_with_queue`]
//   同时交给容器里的 manager 与本对象 ⇒ "谁发的"和"谁收的"是同一条队列（这一条是**原版形状**）。

/// 事件通道的替身（**scaffold**；原版是 `GraphwarEventHandler` + `GraphwarGameClient` 的那个字段）。
///
/// 生命周期：挂在 `KERNEL_BUS` 这个 `thread_local` 上（节点层随手可取，见
/// [`install_kernel_bus`]）。原版那条链是"节点 → `GraphwarRootNode +0x1668` → `GraphwarBackend +0x220`
/// → 容器 → `get_module`"，本层没有那条对象图 ⇒ 用 thread-local 代替（**形状不同**，
/// 但"从容器里按类型取回 manager"这一步仍是原版的 `get_module`）。
pub struct KernelBus {
    /// 那条唯一的出站队列（原版：`GraphwarGameClient` 持有、其余 manager 共享）。
    queue: Rc<RefCell<GraphwarEventQueue>>,
    /// 容器（22 个 manager，原版 `GraphwarBackend +0x220` 的那个 `Rc<RefCell<…>>`）。
    wiring: RootWiring,
    /// **原版那两条函数的归属地**（T49 搬回 `src/graphwar_event_handler.rs`）：
    /// `subscribe_to_event`（`0x3d38f0`）的订阅表 + `process_events`（`0x3d3630`）的投递泵。
    ///
    /// 本层剩下的 `frames` / `ticks` / `probes` / `clock_override` 才是**我方接线**。
    handler: GraphwarEventHandler,
    delivered: Vec<Event>,
    pumps: i64,
    /// [`KernelBus::drive_frame`] 被调过几次（= 帧数，观测点）。
    frames: i64,
    /// `tick()`（`GraphwarGameClient::tick`，x86 `0x518240`）累计被调过几次（观测点）。
    ticks: i64,
    /// `get_time_to_tick()`（x86 `0x519450`）累计被调过几次（观测点）。
    ///
    /// 原版实测口径：**帧数 + due tick 数**（`docs/16-client.md` §48.4 的 `112 = 52 + 60`）。
    probes: i64,
    /// **虚拟时钟**（`None` = 读容器里 `GraphwarTickHandler` 的真读数）。
    ///
    /// 原版 `EntityDrawer::draw` 的 `V` 就是 `get_fractional_tick()`（x86 `0x519530` 的返回值）。
    /// 默认读取自构造时刻起算的单调时间。测试可以显式提供固定的分数 tick。
    /// 这个"摆时钟"的口子与 [`crate::graphwar_plane`] 的
    /// `set_fractional_tick` 是同一种**我方接线口**：只摆时钟、不碰数据。
    clock_override: Option<f64>,
}

impl KernelBus {
    /// 那条共享队列（给需要自己 `add_event` 的地方）。
    pub fn queue(&self) -> Rc<RefCell<GraphwarEventQueue>> {
        Rc::clone(&self.queue)
    }

    /// 容器本体（`get_module` 的入口）。
    pub fn wiring(&self) -> &RootWiring {
        &self.wiring
    }

    /// 调试口把非法名字报告为 false，不把它送入原版的 panic 分支。
    pub fn subscribe(&mut self, name: &str) -> bool {
        if Event::from_dispatch_name(name).is_none() {
            return false;
        }
        self.handler.subscribe_to_event(name, Box::new(|_| {}));
        true
    }

    /// 某个事件名上挂了几个订阅者（转发）。
    pub fn subscriber_count(&self, name: &str) -> usize {
        self.handler.subscriber_count(name)
    }

    /// 订阅表原样给出（`(名字, 个数)`，转发）。
    pub fn subscribers(&self) -> Vec<(&'static str, usize)> {
        self.handler.subscribers()
    }

    /// 复用投递循环的单步操作，按出队顺序收集有订阅者的事件编号。
    /// 原版 `process_events` 不返回该列表。
    pub fn pump(&mut self) -> Vec<Event> {
        self.pumps += 1;
        let delivered = self.handler.process_observed();
        self.delivered.extend_from_slice(&delivered);
        delivered
    }

    /// 已投递事件（按投递顺序，仅观测）。
    pub fn delivered(&self) -> &[Event] {
        &self.delivered
    }

    /// `pump()` 被调过几次（仅观测）。
    pub fn pumps(&self) -> i64 {
        self.pumps
    }

    /// 队列里还压着几条（没 `pump` 之前）。
    pub fn queue_len(&self) -> usize {
        self.queue.borrow().len()
    }

    // ---- 生产侧：两个 manager 的 setter（原版都是直接调，本层照调） ----

    /// `GraphwarPlanePosManager::set_position`（x86 `0x3c64c0`）：写表 **+ 发 `PosInfo`(26)**。
    ///
    /// 这就是 `pos_info_event` 那条链的**源头**（另一端是 `draw`/`process` 拉表）。
    pub fn set_position(&self, id: u32, pos: [f64; 3]) -> bool {
        let Some(slot) = self.wiring.plane_pos_manager() else {
            return false;
        };
        slot.borrow().set_position(id, pos.into());
        true
    }

    /// `GraphwarGraphicsManager::set_*_graphics`（x86 `0x468c70` / `0x468b60` / `0x468a50`）。
    ///
    /// 演示图形表使用独立队列，将本次修改的通知转给外层观察者。
    pub fn set_graphics(&self, kind: GraphicsKind, id: u32, name: &str) -> bool {
        let Some(graphics) = self.wiring.graphics_manager() else {
            return false;
        };
        let mut manager = graphics.borrow_mut();
        match kind {
            GraphicsKind::Skin => manager.set_skin_graphics(id, name.to_owned()),
            GraphicsKind::Face => manager.set_face_graphics(id, name.to_owned()),
            GraphicsKind::Hat => manager.set_hat_graphics(id, name.to_owned()),
        }
        let outbox = manager.local_outbox().drain_entries();
        drop(manager);
        let mut queue = self.queue.borrow_mut();
        for ev in outbox {
            queue.add_event(ev);
        }
        true
    }

    // ---- 消费侧：**拉**（原版 `draw` / `process` / `get_entity_*_sprite` 就是这么做） ----

    /// 位置表全量：`(entity_id, [pos_x, pos_y, radius])`。
    ///
    /// 原版调用点：`EntityDrawer::draw` x86 `0x4b2890`（`get_all_positions` @`0x4b2e32`、
    /// `get_position` @`0x4b314b`）与 `EntityDrawer::process` x86 `0x4b4b60`
    /// （@`0x4b4f24` / @`0x4b5004`）。
    pub fn positions(&self) -> Vec<(u32, [f64; 3])> {
        let Some(slot) = self.wiring.plane_pos_manager() else {
            return Vec::new();
        };
        let m = slot.borrow();
        m.get_all_positions()
            .into_iter()
            .filter_map(|id| m.get_position(id).map(|p| (id, p.into())))
            .collect()
    }

    /// 三张外观表之一（`entity_id → 名字`）。
    pub fn graphics(&self, kind: GraphicsKind) -> Vec<(u32, String)> {
        let Some(graphics) = self.wiring.graphics_manager() else {
            return Vec::new();
        };
        let manager = graphics.borrow();
        manager.table(kind).iter().map(|(id, name)| (*id, name.clone())).collect()
    }

    /// `GraphwarTickHandler::get_fractional_tick`（x86 `0x519530`）——
    /// `EntityDrawer::draw` 里那个驱动量 `V`（`0x4b2e10 call 0x519530`）。
    pub fn fractional_tick(&self) -> f64 {
        if let Some(v) = self.clock_override {
            return v;
        }
        match self.wiring.tick_handler() {
            Some(handler) => handler.borrow().get_fractional_tick(),
            None => 0.0,
        }
    }

    /// 把虚拟时钟摆到 `tick`（`None` = 恢复读 `GraphwarTickHandler` 的真读数）。
    ///
    /// 同 [`Self::fractional_tick`] 的注释：这是**我方接线口**（摆时钟不是复原）。
    pub fn set_clock(&mut self, tick: Option<f64>) {
        self.clock_override = tick;
    }

    /// 现在这个时钟读数是从哪儿来的：`"override"` / `"tick_handler"` / `"none"`。
    pub fn clock_source(&self) -> &'static str {
        if self.clock_override.is_some() {
            "override"
        } else if self.wiring.tick_handler().is_some() {
            "tick_handler"
        } else {
            "none"
        }
    }
}

/// 演示总线由单调时钟驱动。空槽返回零等待并结束本帧。
impl super::tick_probe::ProcessLoop for KernelBus {
    fn time_to_tick(&mut self) -> Option<std::time::Duration> {
        self.probes += 1;
        match self.wiring.tick_handler() {
            Some(slot) => slot.borrow().get_time_to_tick(),
            None => Some(std::time::Duration::ZERO),
        }
    }

    /// `GraphwarGameClient::tick`（x86 `0x518240`）→ `GraphwarTickHandler::tick`（`0x519840`）。
    ///
    /// 内层按完整载荷执行回调，再把相同顺序的出队记录送往外层观察者。
    fn tick(&mut self) {
        let Some(slot) = self.wiring.tick_handler() else {
            return;
        };
        slot.borrow_mut().tick();
        let produced = self.wiring.pump_session();
        self.ticks += 1;
        let mut queue = self.queue.borrow_mut();
        for ev in produced {
            queue.add_event(ev);
        }
    }

    /// `GraphwarEventHandler::process_events`（x86 `0x3d3630`）= [`KernelBus::pump`]。
    fn process_events(&mut self) -> usize {
        self.pump().len()
    }
}

impl KernelBus {
    /// **每帧推一次**：`GraphwarGameClient::process`（x86 `0x518400`）的宿主入口。
    ///
    /// 原版调用链（全部观测，`docs/16-client.md` §48.2）：
    ///
    /// ```text
    /// 引擎 _process → GraphwarRootNode::process 0x3a5760
    ///   → GraphwarBackend::process 0x515dc0（[+0x1e0] 非空才往下）
    ///     → GraphwarGameClient::process 0x518400（**每帧 1 次**）
    ///        loop { get_time_to_tick 0x519450 ; 欠 ⇒ tick 0x518240 + process_events 0x3d3630 }
    /// ```
    ///
    /// `delta` **不使用**（原版两架构都不读 delta 寄存器，见 §48.3）；参数只是为了与
    /// 引擎 `_process(delta)` / `GraphwarBackend::process(delta)` 的签名一致。
    ///
    /// 入口属于演示总线。联网客户端通过 `GraphwarGameClient::process` 驱动。
    pub fn drive_frame(&mut self, delta: f64) -> crate::_scaffold::live_runtime::FrameTicks {
        self.frames += 1;
        super::tick_probe::process(self, delta)
    }

    /// [`Self::drive_frame`] 被调过几次（= 帧数）。
    pub fn frames(&self) -> i64 {
        self.frames
    }

    /// `tick()`（`0x518240`）累计被调过几次（观测点；驱动过之后应等于 `pumps()`）。
    pub fn ticks(&self) -> i64 {
        self.ticks
    }

    /// `get_time_to_tick()`（`0x519450`）累计被调过几次。
    ///
    /// 原版实测：**帧数 + due tick 数**（§48.4 的 `112 = 52 + 60`）。
    pub fn probes(&self) -> i64 {
        self.probes
    }
}

/// 事件 → `0x3d38f0` 那张表里的派发名（没有名字的两条 = `GameHeartbeat` / `VersionInfo`）。
///
/// **T49**：函数体搬到 [`crate::graphwar_event_handler::dispatch_name`]（它属于
/// `GraphwarEventHandler` 那张订阅表的反向索引，不是接线层的东西）；这里 `pub use`
/// 再导出，老路径 `root_wiring::dispatch_name` 不变。
pub use crate::graphwar_event_handler::dispatch_name;

thread_local! {
    /// 本线程那条事件通道（节点层 [`crate::entity_drawer`] 用它）。
    static KERNEL_BUS: RefCell<Option<Rc<RefCell<KernelBus>>>> = const { RefCell::new(None) };
}

/// 装一条事件通道（**幂等**）：第一次调用时按原版注册序装 22 个槽，并造那条共享队列。
///
/// 原版对应物是 `GraphwarGameClient::new` 里造的队列 + `GraphwarRootNode +0x1668` 那一路；
/// 本层没有那条对象图 ⇒ 装在这里（**我方接线**）。
pub fn install_kernel_bus() -> Rc<RefCell<KernelBus>> {
    if let Some(bus) = kernel_bus() {
        return bus;
    }
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let wiring = RootWiring::assemble_demo_with_queue(Rc::clone(&queue));
    // 从总线安装时刻开始计时，避免把装配耗时计入首帧。
    anchor_tick_handler_to_now(&wiring);
    let bus = Rc::new(RefCell::new(KernelBus {
        handler: GraphwarEventHandler::new(Rc::clone(&queue)),
        queue,
        wiring,
        delivered: Vec::new(),
        pumps: 0,
        frames: 0,
        ticks: 0,
        probes: 0,
        clock_override: None,
    }));
    KERNEL_BUS.with(|slot| *slot.borrow_mut() = Some(Rc::clone(&bus)));
    bus
}

/// 把容器里那台 `GraphwarTickHandler` 的基准点摆到"现在"。
///
/// 在装配完成后重新采样 Instant，避免把宿主初始化耗时计入第一帧。
/// 返回 `false` = 容器里没有 tick handler（装配失败）。
pub fn anchor_tick_handler_to_now(wiring: &RootWiring) -> bool {
    let Some(slot) = wiring.tick_handler() else {
        return false;
    };
    let mut handler = slot.borrow_mut();
    handler.base = std::time::Instant::now();
    handler.elapsed = std::time::Duration::ZERO;
    handler.frozen_now = None;
    handler.current_tick = 0;
    true
}

/// 现在这条通道（没装过 ⇒ `None`）。
pub fn kernel_bus() -> Option<Rc<RefCell<KernelBus>>> {
    KERNEL_BUS.with(|slot| slot.borrow().clone())
}

/// 拆掉通道（验收脚本每次开新一轮时用；原版没有这个操作）。
pub fn uninstall_kernel_bus() {
    KERNEL_BUS.with(|slot| *slot.borrow_mut() = None);
}

// ---------------------------------------------------------------------------
// 6. 单测（**不碰引擎**：本文件零 Godot 依赖）
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    /// 22 个名字都必须能在原版 25 型台账里查到（名字不是我们编的），
    /// 且 `SLOTS` 与 `Wired::ALL` 一一对应、尺寸与 25 型台账一致。
    #[test]
    fn the_twenty_two_names_come_from_the_module_ledger() {
        assert_eq!(Wired::ALL.len(), Wired::COUNT);
        assert_eq!(Wired::COUNT, 22);
        assert_eq!(SLOTS.len(), Wired::COUNT);
        for (i, w) in Wired::ALL.into_iter().enumerate() {
            let entry = graphwar_module_container::find(w.type_name())
                .unwrap_or_else(|| panic!("{} 不在 MODULES 里", w.type_name()));
            assert_eq!(entry.module_path, w.module_path(), "{} 的模块名对不上", w.type_name());
            assert_eq!(Wired::from_type_name(w.type_name()), Some(w));
            assert_eq!(Wired::from_module_path(w.module_path()), Some(w));
            // SLOTS 与 ALL 同序、同型
            let slot = &SLOTS[i];
            assert_eq!(slot.wired, w, "SLOTS[{}] 与 Wired::ALL[{}] 不同序", i, i);
            assert_eq!(slot.type_name, w.type_name());
            assert_eq!(slot.module_path, w.module_path());
            // 尺寸：两份台账必须说同一个数（25 型台账 vs 本文件）
            assert_eq!(slot.size, entry.size, "{} 的 size_of 对不上", w.type_name());
        }
        // 模块名互不相同（否则 `from_module_path` 会歧义）
        let mut paths: Vec<&str> = Wired::ALL.iter().map(|w| w.module_path()).collect();
        paths.sort_unstable();
        paths.dedup();
        assert_eq!(paths.len(), Wired::COUNT);
    }

    /// 顺序是**原版注册序**，不是字典序、也不是按尺寸排——逐条钉死。
    ///
    /// 这一条就是 `docs/16-client.md` §41.2 那张表的机器可读版：
    /// 两架构的 `size_of::<RefCell<M>>` 序列完全相同，所以顺序错一位就会在这里红。
    #[test]
    fn registration_order_is_the_original_call_order() {
        let names: Vec<&str> = Wired::ALL.iter().map(|w| w.type_name()).collect();
        assert_eq!(
            names,
            vec![
                "GraphwarTickHandler",
                "GraphwarClientConnectionHandler",
                "GraphwarLocalPlayerManager",
                "GraphwarPlayerManager",
                "GraphwarSoldierManager",
                "GraphwarPlanePosManager",
                "GraphwarGameStateManager",
                "GraphwarFunctionManager",
                "GraphwarTargetManager",
                "GraphwarTeamManager",
                "GraphwarLifeManager",
                "GraphwarObstacleManager",
                "GraphwarTurnManager",
                "GraphwarEffectManager",
                "GraphwarModeManager",
                "GraphwarGraphicsManager",
                "GraphwarEntityEffectManager",
                "GraphwarComputerPlayerManager",
                "FunctionHistoryRecorder",
                "GraphwarNameManager",
                "GraphwarColorManager",
                "GraphwarRankManager",
            ]
        );
        // 22 个字 = 两架构逐位相等的那串 `size_of::<RefCell<M>>`
        let refcell_sizes: Vec<u32> = SLOTS.iter().map(|s| s.size + 8).collect();
        assert_eq!(
            refcell_sizes,
            vec![
                80, 120, 72, 80, 80, 32, 304, 40, 80, 40, 80, 88, 40, 80, 40, 176, 80, 80, 56, 80,
                128, 80
            ]
        );
    }

    /// 没装的原版型一律 `placeholder`；装了的报四档之一（[`SLOT_TIERS`]）。
    ///
    /// ⚠️ 任务 28 前这条断言写的是「装了的分两档（真类型 / 空占位）」——那正是
    /// "结构解没解"与"行为接没接"被一个词混起来的来源（见模块文档"槽位复原档位"）。
    #[test]
    fn unwired_module_types_are_placeholders() {
        // 客户端**不**注册的那 3 型（25 − 22）：服务端 / backend 才装
        assert_eq!(slot_status("GraphwarBanList"), SLOT_PLACEHOLDER);
        assert_eq!(slot_status("GraphwarServerConnectionHandler"), SLOT_PLACEHOLDER);
        assert_eq!(slot_status("GraphwarGameRecorder"), SLOT_PLACEHOLDER);
        assert_eq!(slot_status("GraphwarTickHandler"), SLOT_WIRED);
        assert_eq!(slot_status("GraphwarClientConnectionHandler"), SLOT_WIRED);
        assert_eq!(slot_status("GraphwarFunctionManager"), SLOT_WIRED);
        assert_eq!(
            slot_status("GraphwarPlanePosManager"),
            SLOT_WIRED,
            "任务 36：24 B 布局逐字段解出 + 订 2/发 1/处理 1 + 9 条交互断言"
        );
        assert_eq!(
            slot_status("GraphwarTurnManager"),
            SLOT_WIRED,
            "任务 40：订 2（new_connection / entity_removed）+ 发 TurnInfo(43) + 交互断言"
        );
        assert_eq!(
            slot_status("GraphwarGameStateManager"),
            SLOT_WIRED,
            "第 7 槽使用有七条订阅的状态管理器"
        );
        // 胡编的名字
        assert_eq!(slot_status("nonsense"), SLOT_UNKNOWN);
        assert_eq!(slot_status("graphwar_turn_manager"), SLOT_UNKNOWN, "只认类型名，不认模块名");
        // 25 型里 22 个是本层的槽（四档合计 22），3 个是 placeholder
        let mut tally = [0usize; SLOT_TIERS.len()];
        for m in graphwar_module_container::MODULES {
            if let Some(i) = SLOT_TIERS.iter().position(|t| *t == slot_status(m.name)) {
                tally[i] += 1;
            }
        }
        assert_eq!(
            tally,
            [WIRED_TIER_COUNT, LAYOUT_TIER_COUNT, ASSEMBLED_TIER_COUNT, STUB_TIER_COUNT],
            "四档计数（wired / layout / assembled / stub）"
        );
        assert_eq!(tally.iter().sum::<usize>(), Wired::COUNT);
        let placeholders = graphwar_module_container::MODULES
            .iter()
            .filter(|m| slot_status(m.name) == SLOT_PLACEHOLDER)
            .count();
        assert_eq!(placeholders, 3);
        assert_eq!(graphwar_module_container::MODULES.len(), 25);
    }

    /// 档位表逐槽钉死（顺序 = 注册序）：每个槽的取值都不许漂，且必须落在四个词里。
    ///
    /// 这一条是 `client/tools/assemble_check.gd` 里 `WIRED_TIER` 的机器可读版；
    /// 两边任何一边改了、另一边没改，都会红一处（任务 28 的病根就是只有一边改）。
    #[test]
    fn slot_tiers_are_the_four_word_vocabulary() {
        let tiers: Vec<&str> = Wired::ALL.iter().map(|w| w.status()).collect();
        assert_eq!(tiers, [SLOT_WIRED; 22]);
        for w in Wired::ALL {
            assert!(
                SLOT_TIERS.contains(&w.status()),
                "{} 报了词表外的档位 {}",
                w.type_name(),
                w.status()
            );
            assert_eq!(slot_status(w.type_name()), w.status(), "静态台账与 slot_status 必须同源");
        }
        let probes = Wired::ALL
            .into_iter()
            .filter(|w| w.kind() == SlotKind::Stub)
            .collect::<Vec<_>>();
        assert!(probes.is_empty(), "全部 22 槽均已切换为真实管理器类型，0 个 Stub 槽");
        for slot in SLOTS {
            assert_eq!(slot.wired.kind(), slot.kind, "{}", slot.wired.type_name());
        }
        assert_eq!(slot_status("GraphwarLifeManager"), SLOT_WIRED);
        // 任务 74 的三格：容器 + 事件流两方向（订阅/发布都指到指令）+ 交互断言
        assert_eq!(
            slot_status("GraphwarRankManager"),
            SLOT_WIRED,
            "订 2（0x454fb5/0x455006）+ 发 2（0x454e35/0x45511f）+ rank.* 9 条读数"
        );
        assert_eq!(
            slot_status("GraphwarNameManager"),
            SLOT_WIRED,
            "订 2（0x519209/0x519255）+ 发 2（0x518fe5/0x5193e8）+ name.* 8 条读数；x86 new = 0x519100"
        );
        assert_eq!(
            slot_status("GraphwarLocalPlayerManager"),
            SLOT_WIRED,
            "订 3（0x5179d4/0x517a27/0x517a77）+ 发 6（5 连发 + 0x51a5bb）+ local_player.* 12 条读数"
        );
        assert_eq!(Wired::LifeManager.kind(), SlotKind::RealType);
        assert_eq!(Wired::TickHandler.kind(), SlotKind::RealType);
    }

    /// 空容器：22 个都查不到（这一条是"按类型断言"的反面——数量 0，但不是靠数量判的）。
    #[test]
    fn empty_container_has_none_of_the_twenty_two() {
        let wiring = RootWiring::empty();
        assert_eq!(wiring.len(), 0);
        assert!(wiring.is_empty());
        for w in Wired::ALL {
            assert!(!wiring.has(w), "{} 不该在空容器里", w.type_name());
            assert!(!wiring.retrievable(w), "{} 不该能从空容器取回", w.type_name());
            assert!(!wiring.has_name(w.type_name()));
            assert!(!wiring.retrievable_name(w.type_name()));
        }
        assert!(wiring.game_state().is_none());
        assert!(wiring.turn_manager().is_none());
        assert!(wiring.player_manager().is_none());
        assert!(wiring.soldier_manager().is_none());
        assert!(wiring.team_manager().is_none());
        assert!(wiring.mode_manager().is_none());
        assert!(wiring.registered().is_empty());
    }

    /// 装配后：22 个都能**按类型**查/取回，且 `get_module` 能 downcast。
    #[test]
    fn assemble_registers_twenty_two_modules_retrievable_by_type_id() {
        let wiring = RootWiring::assemble_demo();
        assert_eq!(wiring.len(), Wired::COUNT);
        for w in Wired::ALL {
            assert!(wiring.has(w), "{} 装配后查不到（键不在）", w.type_name());
            assert!(wiring.retrievable(w), "{} 装配后取不回来（downcast 失败）", w.type_name());
            assert!(wiring.has_name(w.type_name()));
            assert!(wiring.retrievable_name(w.type_name()));
        }
        assert_eq!(wiring.registered().len(), Wired::COUNT);
        assert_eq!(wiring.registered_names(), Wired::ALL.iter().map(|w| w.type_name()).collect::<Vec<_>>());
        assert_eq!(wiring.real_managers().len(), Wired::REAL_COUNT);
        assert_eq!(wiring.stub_managers().len(), Wired::STUB_COUNT);
        // 客户端不注册的 3 型：容器里确实没有键
        for name in ["GraphwarBanList", "GraphwarServerConnectionHandler", "GraphwarGameRecorder"] {
            assert!(!wiring.has_name(name), "{} 不该在客户端容器里", name);
        }

        // 取回的对象是活的：3 个假士兵 / 2 个玩家
        let game = wiring.game_state().expect("GameStateManager 取不回来");
        assert_eq!(game.borrow().state, crate::_scaffold::turnstate::GameState::Connecting);
        let turns = wiring.turn_manager().expect("TurnManager 取不回来");
        assert_eq!(std::mem::size_of_val(&*turns.borrow()), 32, "原版 GraphwarTurnManager 32 字节");
        {
            let turns_ref = turns.borrow();
            let data = turns_ref.data.lock().unwrap();
            assert_eq!(data.players.get(&1).map(|p| p.soldiers.len()), Some(2));
            assert_eq!(data.players.get(&2).map(|p| p.soldiers.len()), Some(1));
        }
        let history = wiring.history().expect("FunctionHistoryRecorder 取不回来");
        assert_eq!(std::mem::size_of_val(&*history.borrow()), 48, "原版 FunctionHistoryRecorder 48 字节");
        let players = wiring.player_manager().expect("PlayerManager 取不回来");
        assert_eq!(players.borrow().len(), DEMO_PLAYERS.len());
        assert_eq!(players.borrow().get_player_connection_id(1), Some(1));
        assert_eq!(players.borrow().get_player_connection_id(2), Some(2));

        // 新装的几个：取回来读一次，证明不是"只有个键"
        let soldiers = wiring.soldier_manager().expect("SoldierManager 取不回来");
        assert_eq!(soldiers.borrow().len(), DEMO_SOLDIERS.len());
        let teams = wiring.team_manager().expect("TeamManager 取不回来");
        assert_eq!(teams.borrow().len(), DEMO_PLAYERS.len());
        let modes = wiring.mode_manager().expect("ModeManager 取不回来");
        assert_eq!(modes.borrow().axis_mode, AxisMode::EveryUnit);
        assert_eq!(modes.borrow().time_mode, TimeMode::Timer1m);

        // 同一个 `Rc`：通过容器两次取回，是同一个对象
        let a = wiring.turn_manager().unwrap();
        let b = wiring.turn_manager().unwrap();
        assert!(Rc::ptr_eq(&a, &b), "两次 get_module 必须拿到同一个 Rc");
    }

    /// 演示数据自洽：士兵 id 不重复、两队都有人、玩家表的士兵 id 都在士兵表里。
    #[test]
    fn demo_data_is_self_consistent() {
        let mut ids: Vec<i64> = DEMO_SOLDIERS.iter().map(|s| s.id).collect();
        ids.sort_unstable();
        ids.dedup();
        assert_eq!(ids.len(), DEMO_SOLDIERS.len());
        // id 从 1 起（0 是"没有射手"的哨兵）
        assert!(ids.iter().all(|id| *id > 0));

        let targets = demo_targets();
        assert_eq!(targets.len(), DEMO_SOLDIERS.len());
        assert_eq!(targets[0].id, DEMO_SOLDIERS[0].id);
        assert_eq!(targets[0].x, DEMO_SOLDIERS[0].x);

        let mut rostered: Vec<i64> = DEMO_PLAYERS.iter().flat_map(|p| p.soldiers.iter().copied()).collect();
        rostered.sort_unstable();
        assert_eq!(rostered, ids, "玩家表的士兵 id 必须与士兵表一致");

        // 队伍分布：一队两人、二队一人（左右分布照 `Team` 的观测判据）
        let team_one: Vec<i64> =
            DEMO_PLAYERS.iter().filter(|p| p.team == Team::One).flat_map(|p| p.soldiers.iter().copied()).collect();
        assert_eq!(team_one, vec![1, 2]);
        for s in DEMO_SOLDIERS {
            if team_one.contains(&s.id) {
                assert!(s.x <= 0.0, "队伍一（One）的士兵在 {} 侧", s.x);
            } else {
                assert!(s.x >= 0.0, "队伍二（Two）的士兵在 {} 侧", s.x);
            }
            assert!(s.radius > 0.0);
            assert!(!s.name.is_empty());
        }
        assert_eq!(demo_room().turn_mode, "SequentialTurns");
        // 本机配置是**空串**（我们不复原资产名，见 `DEMO_LOCAL_PROFILE` 的文档）
        assert!(DEMO_LOCAL_PROFILE.name.is_empty());
    }

    /// `clone()` 出来的是**同一个容器**（`Rc` 克隆），不是深拷贝。
    #[test]
    fn clone_shares_the_same_container() {
        let a = RootWiring::assemble_demo();
        let b = a.clone();
        assert!(Rc::ptr_eq(&a.container(), &b.container()));
        assert_eq!(b.len(), Wired::COUNT);
    }

    // ---- 任务 19 的 5 个 + 任务 40 的 6 个："一次最小交互后取回正确值"（**证据主体**）----
    //
    // ⚠️ 这 5 条断言证明的是"装配好的对象能交互、读回来的是真表里的值"，
    // **不**证明原版行为。原版每个入口的证据在各 manager 文件的文档块与
    // `docs/16-client.md` §43。
    //
    // headless 那一侧（`client/tools/assemble_check.gd` 的 `manager_probe_selftest`）
    // 读的是同一个 [`RootWiring::interaction_selftest`]，**两边数字必须一致**。

    /// 22 个演示槽的读回顺序，与引擎检查脚本互校。
    fn expected_selftest() -> Vec<(&'static str, String)> {
        [
            // ① LifeManager
            ("life.alive", "1"),
            ("life.death_tick", "42"),
            ("life.due_at_42", "1"),
            ("life.death_tick_after", "none"),
            ("life.subs", "3"),
            // ② TargetManager
            ("target.contains", "true"),
            ("target.replayed", "1"),
            ("target.removed", "true"),
            ("target.contains_after", "false"),
            ("target.subs", "2"),
            // ③ ObstacleManager
            ("obstacle.hit_after_add", "true"),
            ("obstacle.hit_far", "false"),
            ("obstacle.pending", "1"),
            ("obstacle.due_164", "0"),
            ("obstacle.due_165", "1"),
            ("obstacle.hit_after_destroy", "false"),
            ("obstacle.subs", "1"),
            // ④ FunctionManager
            ("function.text", "x"),
            ("function.active_tick", "100"),
            ("function.without_points", "false"),
            ("function.active_at_101", "1"),
            ("function.active_at_100", "0"),
            ("function.active_at_200", "0"),
            ("function.subs", "0"),
            ("function.published", "35,36,37"),
            // ⑤ TickHandler
            ("tick.delta", "1"),
            ("tick.event_tag", "0"),
            ("tick.at_500ms", "30"),
            ("tick.subs", "1"),
            ("connection.subs", "26"),
            ("connection.first", "1"),
            ("connection.repeat", "0"),
            ("connection.id", "92"),
            ("connection.sync", "true"),
            ("connection.state", "0"),
            // ⑥ TurnManager（原版 GraphwarTurnManager）：next_turn → TurnInfo(43) + EndOfTurnInfo(49)
            ("turn.soldier", "9023"),
            ("turn.on_turn", "true"),
            ("turn.emitted", "43,49"),
            ("turn.subs", "2"),
            ("turn.removed", "true"),
            ("turn.present_after", "false"),
            // ⑦ PlayerManager：add_player → connection_of；级联 ConnectionRemoved(6)
            ("player.conn", "9025"),
            ("player.emitted", "1"),
            ("player.subs", "2"),
            ("player.replayed", "3"),
            ("player.cascade", "true"),
            ("player.outbox", "5"),
            // ⑧ TeamManager：add_to_team → get_team；pick_team(0x3c1b40)
            ("team.added", "Team2"),
            ("team.counts", "1,2"),
            ("team.pick", "Team1"),
            ("team.subs", "2"),
            ("team.replayed", "3"),
            ("team.removed", "1"),
            ("team.outbox", "5"),
            // ⑨ ModeManager：set_axis_mode(0x497dc8) → AxisModeInfo(45)；末尾复位
            ("mode.axis", "2"),
            ("mode.replayed", "3"),
            ("mode.restored", "true"),
            ("mode.outbox", "5"),
            ("mode.subs", "1"),
            // ⑩ EntityEffectManager：出生登记 → 死亡结算读回同一格
            ("entity_effect.kind", "1"),
            ("entity_effect.emitted", "1"),
            ("entity_effect.subs", "2"),
            ("entity_effect.replayed", "1"),
            ("entity_effect.removed", "true"),
            ("entity_effect.after", "true"),
            ("entity_effect.outbox", "2"),
            // ⑪ EffectManager：add_effect → EffectInfo(44)；tick_event 到期回收不发声
            ("effect.kind", "0"),
            ("effect.emitted", "1"),
            ("effect.subs", "1"),
            ("effect.due_early", "0"),
            ("effect.due_at", "1"),
            ("effect.gone", "true"),
            ("effect.outbox", "1"),
            // ⑫ PlanePosManager（任务 36）：set_position → get_position → 全量重播 → 删除
            ("plane_pos.empty", "true"),
            ("plane_pos.position", "1.5,-2.5,0.5"),
            ("plane_pos.tag", "true"),
            ("plane_pos.emitted", "1"),
            ("plane_pos.all", "1"),
            ("plane_pos.replayed", "1"),
            ("plane_pos.removed", "true"),
            ("plane_pos.after", "true"),
            ("plane_pos.subs", "2"),
            // ⑬ RankManager（任务 74）：set_rank(0x455090) → 发 (67) → 重播 → 删
            ("rank.rank_of", "3"),
            ("rank.triple", "1,3,9011"),
            ("rank.emitted", "1"),
            ("rank.replayed", "1"),
            ("rank.replay_flag", "1"),
            ("rank.outbox_after_replay", "2"),
            ("rank.removed", "true"),
            ("rank.present_after", "false"),
            ("rank.subs", "2"),
            // ⑭ NameManager（任务 74）：set_name(0x519350) → 发 (60) → 重播 → 删
            ("name.name_of", "gw2"),
            ("name.event", "gw2,9012"),
            ("name.emitted", "1"),
            ("name.replayed", "1"),
            ("name.outbox_after_replay", "2"),
            ("name.removed", "true"),
            ("name.present_after", "false"),
            ("name.subs", "2"),
            // ⑮ LocalPlayerManager（任务 74）：connected→(8)、首次 player_info→5 连发、retain 删
            ("local_player.before_connect", "0"),
            ("local_player.connected", "true"),
            ("local_player.conn", "9030"),
            ("local_player.emitted_connect", "1"),
            ("local_player.tags", "59,50,52,54,66"),
            ("local_player.rank_req", "1,4,9013"),
            ("local_player.emitted_requests", "6"),
            ("local_player.second", "0"),
            ("local_player.ids", "2"),
            ("local_player.removed", "1"),
            ("local_player.ids_after", "1"),
            ("local_player.subs", "3"),
            // ⑯ ColorManager（任务 77）：add_team_color(0x464d10) 发 (61) → 读回 → 重播 → 删
            ("color.rgb", "186,42,32"),
            ("color.read_back", "186,42,32"),
            ("color.emitted", "1"),
            ("color.replayed", "1"),
            ("color.outbox_after_replay", "2"),
            ("color.removed", "true"),
            ("color.present_after", "false"),
            ("color.subs", "2"),
            // ⑰ SoldierManager（任务 77）：add_soldier 发 (15)、级联发 (14)、整表重播 N 条
            ("soldier.owner", "9043"),
            ("soldier.emitted_add", "1"),
            ("soldier.rows", "4"),
            ("soldier.cascade", "1"),
            ("soldier.cascade_tag", "14"),
            ("soldier.replayed", "3"),
            ("soldier.subs", "2"),
            // ⑱ GraphicsManager（任务 77）：三个 setter 51/53/55 → 重播同序 → 三张表各删
            ("graphics.skin", "yellow"),
            ("graphics.emitted", "3"),
            ("graphics.tags", "51,53,55"),
            ("graphics.replayed", "3"),
            ("graphics.outbox_after_replay", "6"),
            ("graphics.removed", "3"),
            ("graphics.present_after", "false"),
            ("graphics.outbox_after_remove", "0"),
            ("graphics.subs", "2"),
            // ⑲ FunctionHistoryRecorder（任务 77）：tag 35 才收、None 丢、发 0 条
            ("history.recorded", "true"),
            ("history.len", "1"),
            ("history.first", "x,0xff0000,9045"),
            ("history.wrong_tag", "false"),
            ("history.none_text", "false"),
            ("history.len_after_rejected", "1"),
            ("history.emitted", "0"),
            ("history.subs", "1"),
            // ⑳ ComputerPlayerManager（任务 79）：建档 5 条身份请求 + `state` 3→1→3
            ("computer.tags", "59,50,52,54,66"),
            ("computer.level", "1000"),
            ("computer.limit", "200"),
            ("computer.state_add", "3"),
            ("computer.think", "9046,9050,200"),
            ("computer.state_spawn", "1"),
            ("computer.blocked_while_running", "true"),
            ("computer.reset", "1"),
            ("computer.state_after_tick", "3"),
            ("computer.removed", "true"),
            // ㉑ GameStateManager（任务 95）：订阅 7 / 入方向 tick(0) / 无到期不发 /
            // 发布 TurnCountInfo(58) / 状态写读 7（末尾复位）
            ("game_state.subs", "7"),
            ("game_state.due", "0"),
            ("game_state.delivered_tag", "0"),
            ("game_state.outbox", "0"),
            ("game_state.publish_tag", "58"),
            ("game_state.turn_count", "7"),
            // 第 7 槽的连接、同步和投票交互
            ("game_state.new_connection", "30,29"),
            ("game_state.new_connection_locked", "6"),
            ("game_state.function_points", "38"),
            ("game_state.skip_vote", "AllVoted"),
            ("game_state.connection_removed", "14,30,73|settle=true"),
        ]
        .into_iter()
        .map(|(k, v)| (k, v.to_string()))
        .collect()
    }

    /// 5 个槽都能**按类型**取回（不是按数量），且取回来的是各自的类型。
    #[test]
    fn the_five_managers_are_retrievable_by_type() {
        let wiring = RootWiring::assemble_demo();
        assert!(wiring.tick_handler().is_some(), "TickHandler 取不回来");
        assert!(wiring.life_manager().is_some(), "LifeManager 取不回来");
        assert!(wiring.target_manager().is_some(), "TargetManager 取不回来");
        assert!(wiring.function_manager().is_some(), "FunctionManager 取不回来");
        assert!(wiring.obstacle_manager().is_some(), "ObstacleManager 取不回来");
        assert!(wiring.plane_pos_manager().is_some(), "PlanePosManager 取不回来（任务 36）");
        // 空容器：这几个都取不回来（反面）
        let empty = RootWiring::empty();
        assert!(empty.tick_handler().is_none());
        assert!(empty.life_manager().is_none());
        assert!(empty.target_manager().is_none());
        assert!(empty.function_manager().is_none());
        assert!(empty.obstacle_manager().is_none());
        assert!(empty.plane_pos_manager().is_none());
        // 同一个 `Rc`：两次取回是同一对象
        let a = wiring.life_manager().unwrap();
        let b = wiring.life_manager().unwrap();
        assert!(Rc::ptr_eq(&a, &b));
    }

    /// **一次最小交互后取回正确值**：**164** 条逐条比对（这就是 headless probe 的期望串；
    /// 任务 36 之前是 65 条（+`PlanePosManager` 9 条 = 74）；任务 74 再加 29 条
    /// （`Rank` 9 + `Name` 8 + `LocalPlayer` 12）；任务 77 再加 32 条；任务 79 再加 10 条（`Computer`）。
    #[test]
    fn one_minimal_interaction_per_manager_reads_back_the_written_value() {
        let wiring = RootWiring::assemble_demo();
        assert_eq!(wiring.interaction_selftest(), expected_selftest());
    }

    /// `PlanePosManager` 槽（任务 36）：容器里装的是**原版模块文件里的类型**，
    /// 位置表换输入读回值跟着变，事件走的是它自己的 `Rc<RefCell<GraphwarEventQueue>>`。
    #[test]
    fn the_plane_pos_slot_holds_the_real_type_and_tracks_writes() {
        let wiring = RootWiring::assemble_demo();
        let slot = wiring.plane_pos_manager().expect("PlanePosManager 取不回来");
        let mut m = slot.borrow_mut();
        // 布局：3 个字段的偏移就是原版那三个（`src/graphwar_plane_pos_manager.rs` 的硬闸已断，
        // 这里再从"容器里那一份"断一次尺寸）
        assert_eq!(std::mem::size_of_val(&*m), 24, "原版 24 字节");
        // 写 → 读回（换 id / 换值）
        m.set_position(9101, [0.25, -0.5, 0.75].into());
        m.set_position(9102, [7.0, 8.0, 9.0].into());
        assert_eq!(m.get_position(9101), Some([0.25, -0.5, 0.75].into()));
        assert_eq!(m.get_position(9102), Some([7.0, 8.0, 9.0].into()));
        let mut ids = m.get_all_positions();
        ids.sort_unstable();
        assert_eq!(ids, vec![9101, 9102]);
        // 全量重播 = 表里有几格就发几条（顺序是散列序，不比顺序）
        let _ = m.event_queue.borrow_mut().drain_tags();
        m.send_all_info_events();
        assert_eq!(m.event_queue.borrow().len(), 2);
        // 删除：只认 tag 14
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9101 }));
        assert_eq!(m.get_position(9101), None);
        assert_eq!(m.get_position(9102), Some([7.0, 8.0, 9.0].into()));
        let _ = m.event_queue.borrow_mut().drain_tags();
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9102 }));
        assert!(m.get_all_positions().is_empty());
    }

    /// 自检可重复调用：两次返回**完全一样**（headless probe 连调两次比对这一条）。
    #[test]
    fn the_interaction_selftest_is_idempotent() {
        let wiring = RootWiring::assemble_demo();
        let first = wiring.interaction_selftest_strings();
        let second = wiring.interaction_selftest_strings();
        assert_eq!(first, second, "重复调用必须给出同一串 名字=值");
        assert_eq!(first.len(), 164);
        let expected: Vec<_> = expected_selftest()
            .into_iter()
            .map(|(key, value)| format!("{key}={value}"))
            .collect();
        assert_eq!(first, expected);
        let c = wiring.client_connection().unwrap();
        let c = c.borrow();
        assert_eq!((c.connection_id, c.latched), (None, false));
    }

    /// 取回来的值不是常量：换一个输入，读回来的就变了（防"probe 直接 return 常量"）。
    #[test]
    fn the_read_back_values_track_the_written_state() {
        let wiring = RootWiring::assemble_demo();

        // LifeManager：换 id / 换 tick / 换 alive
        let life = wiring.life_manager().expect("LifeManager 取不回来");
        {
            let mut l = life.borrow_mut();
            l.set_alive(9011, false, None);
            assert_eq!(l.get_alive(9011), Some(false), "写 false 就该读回 0");
            l.set_alive(9011, true, None);
            assert_eq!(l.get_alive(9011), Some(true), "写 true 就该读回 1");
            // 期望值改自「`set_queued_death` 之后 `get_death_tick` **立刻** == Some(7)」→
            // 「排队只进 pending 表 ⇒ 已发生记录仍是 None；到点提交后才是 Some(7)」。
            // 依据：原版 `set_queued_death`（0x18011b2e0）**全函数不调** `set_alive`，
            // 提交发生在 `handle_tick_event`（0x18011b530）用事件 tick 做等值 `remove_entry` 之后
            // 才 `call set_alive`(0x18011b5bd)（本机 objdump 复核，见 `docs/06-verification.md` (6-186)）。
            // 下面三条断言（没到点不取 / 到点取回 (id, tick) / 值随写入变）一条没删。
            l.set_queued_death(9011, 7);
            assert_eq!(l.get_death_tick(9011), None, "预告阶段不写「已发生」记录");
            assert_eq!(l.pending_count(), 1, "预告进的是 pending 表");
            // 没到点不取
            assert!(l.handle_tick(6).is_empty());
            assert_eq!(l.handle_tick(7), vec![9011]);
            assert_eq!(l.get_death_tick(9011), Some(7), "到点提交后才写「已发生」记录");
        }

        // TargetManager：加两个、删一个
        let target = wiring.target_manager().expect("TargetManager 取不回来");
        {
            let mut t = target.borrow_mut();
            t.add_target(9012);
            t.add_target(9013);
            assert_eq!(t.len(), 2);
            assert!(t.contains(9012) && t.contains(9013));
            t.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9012 }));
            assert!(!t.contains(9012) && t.contains(9013));
        }

        // ObstacleManager：另一个坐标、另一个半径
        let obstacle = wiring.obstacle_manager().expect("ObstacleManager 取不回来");
        {
            let o = obstacle.borrow();
            assert!(!o.is_obstacle(&[10.0, 5.0].into()));
            o.add_obstacle([10.0, 5.0], 2.0);
            assert!(o.is_obstacle(&[10.0, 5.0].into()));
            assert!(o.is_obstacle(&[11.0, 5.0].into()));
            assert!(!o.is_obstacle(&[-10.0, -5.0].into()));
            o.destroy_obstacle([10.0, 5.0], 2.0);
            assert!(!o.is_obstacle(&[10.0, 5.0].into()));
        }
        wiring.pump_session();

        let function = wiring.function_manager().expect("FunctionManager 取不回来");
        {
            let mut f = function.borrow_mut();
            f.set_function(9014, "2", Some("2.00"));
            assert_eq!(f.get_function_text(9014).as_deref(), Some("2"));
            assert_eq!(f.get_corrected_function_text(9014).as_deref(), Some("2.00"));
            f.set_function_active_tick(9014, Some(1000));
            assert_eq!(f.get_function_active_tick(9014), Some(1000));
            assert!(f.get_active_functions_on_tick(1001).is_empty());
            f.set_function_points(9014, Some(vec![(1.0, 2.0).into()]));
            assert!(f.get_active_functions_on_tick(1001).contains(&9014));
            assert!(f.get_active_functions_on_tick(1000).is_empty());
        }
        assert_eq!(
            wiring
                .pump_session()
                .iter()
                .map(GraphwarEvent::wire_tag)
                .collect::<Vec<_>>(),
            [35, 36, 37]
        );

        let tick = wiring.tick_handler().expect("TickHandler 取不回来");
        {
            let mut t = tick.borrow_mut();
            let base = t.current_tick;
            t.tick();
            let a = t.current_tick;
            t.tick();
            let b = t.current_tick;
            t.tick();
            let c = t.current_tick;
            assert_eq!((a, b, c), (base + 1, base + 2, base + 3));
            assert_eq!(t.outbox_len(), 3);
        }
    }

    // ---- 任务 40：第二批 6 个 manager（容器 + 事件流 + 最小交互）----

    /// 6 个都能**按类型**取回，且取回来的是各自的类型（空容器上取不回来）。
    #[test]
    fn the_six_new_managers_are_retrievable_by_type() {
        let wiring = RootWiring::assemble_demo();
        assert!(wiring.turn_manager().is_some(), "TurnManager 取不回来");
        assert!(wiring.player_manager().is_some(), "PlayerManager 取不回来");
        assert!(wiring.team_manager().is_some(), "TeamManager 取不回来");
        assert!(wiring.mode_manager().is_some(), "ModeManager 取不回来");
        assert!(wiring.entity_effect_manager().is_some(), "EntityEffectManager 取不回来");
        assert!(wiring.effect_manager().is_some(), "EffectManager 取不回来");

        let empty = RootWiring::empty();
        assert!(empty.turn_manager().is_none());
        assert!(empty.player_manager().is_none());
        assert!(empty.team_manager().is_none());
        assert!(empty.mode_manager().is_none());
        assert!(empty.entity_effect_manager().is_none());
        assert!(empty.effect_manager().is_none());

        // 同一个 `Rc`：两次取回是同一对象
        let a = wiring.effect_manager().unwrap();
        let b = wiring.effect_manager().unwrap();
        assert!(Rc::ptr_eq(&a, &b));
    }

    /// **事件流是真接上的**：每个 manager 取回后都记着原版 `new` 的那几条订阅，
    /// 且调一次入口之后发件箱里真的多了那条判别值（不是恒空 / 不是常量）。
    ///
    /// 订阅名与条数逐条来自 `docs/16` §50 的指令证据表；这里只钉"接上了"。
    #[test]
    fn the_six_new_managers_have_a_live_event_flow() {
        let wiring = RootWiring::assemble_demo();

        // 订阅方向：名字与条数
        {
            let turn = wiring.turn_manager().unwrap();
            assert_eq!(Rc::weak_count(&turn) - 1, 2, "原版订阅 2 条：new_connection / entity_removed");
            assert_eq!(
                crate::graphwar_turn_manager::SUBSCRIBED_EVENTS,
                ["new_connection_event", "entity_removed_event"]
            );
            wiring.pump_session();
            {
                let mut t = turn.borrow_mut();
                t.set_turn(9101, 9103);
            }
            assert_eq!(
                wiring.pump_session(),
                [GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                    player_id: 9101,
                    soldier_id: 9103,
                })],
                "set_turn 发 TurnInfo(43)"
            );
            turn.borrow_mut()
                .handle_entity_removed_event(&GraphwarEvent::EntityRemoved(
                    ge::EntityRemovedEvent { entity_id: 9101 },
                ));
            assert!(
                !turn.borrow().data.lock().unwrap().players.contains_key(&9101),
                "0x463580 删掉玩家表条目"
            );
            assert!(
                wiring.pump_session().is_empty(),
                "0x463580 不追加事件"
            );
        }
        {
            let player = wiring.player_manager().unwrap();
            let mut p = player.borrow_mut();
            assert_eq!(
                re_meta::graphwar_player_manager::SUBSCRIPTIONS.map(|s| s.name),
                ["new_connection_event", "entity_removed_event"]
            );
            let _ = p.take_outbox();
            p.add_player(9104, 9105);
            assert_eq!(p.take_outbox(), vec![Event::PlayerInfo]);
            p.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9104 }));
            assert_eq!(p.take_outbox().last(), Some(&Event::ConnectionRemoved), "级联发 (6)");
        }
        {
            let team = wiring.team_manager().unwrap();
            let mut t = team.borrow_mut();
            let _ = t.take_outbox();
            assert_eq!(Event::TeamInfo as u16, 24, "original TeamInfo tag");
            assert_eq!(Event::RemoveTeam as u16, 25, "original RemoveTeam tag");
            t.add_to_team(9106, GraphwarTeam::Team1);
            assert_eq!(t.take_outbox(), vec![Event::TeamInfo as u16], "TeamInfo(24)");
            t.remove_from_team(9106);
            assert_eq!(t.take_outbox().last(), Some(&(Event::RemoveTeam as u16)), "RemoveTeam(25)");
        }
        {
            let mode = wiring.mode_manager().unwrap();
            let mut m = mode.borrow_mut();
            m.event_queue.borrow_mut().drain_tags();
            m.set_time_mode(TimeMode::Timer5m);
            assert_eq!(m.event_queue.borrow_mut().drain_tags(), [Event::TimeModeInfo], "TimeModeInfo(48)");
            m.set_time_mode(TimeMode::Timer1m);
            m.event_queue.borrow_mut().drain_tags();
        }
        {
            let ee = wiring.entity_effect_manager().unwrap();
            let mut e = ee.borrow_mut();
            assert_eq!(re_meta::graphwar_entity_effect_manager::SUBSCRIPTIONS, ["new_connection_event", "entity_removed_event"]);
            let _ = e.take_outbox();
            e.register_soldier(9107, None);
            assert_eq!(e.take_outbox(), vec![Event::EntityEffectInfo], "EntityEffectInfo(56)");
        }
        {
            let ef = wiring.effect_manager().unwrap();
            let mut f = ef.borrow_mut();
            assert_eq!(GraphwarEffectManager::SUBSCRIPTION, "tick_event");
            wiring.pump_session();
            f.add_effect(9108, [0.0, 0.0], EffectType::Spark, 0);
            let entries = wiring.pump_session();
            assert!(matches!(entries.as_slice(), [GraphwarEvent::EffectInfo(ge::EffectInfoEvent { effect_id: 9108, .. })]));
            wiring.tick_handler().unwrap().borrow_mut().current_tick = 3600;
            f.tick();
            assert!(f.get_effect(9108).is_none());
            assert_eq!(f.outbox_len(), 0, "tick 不发事件");
        }
    }

    /// 6 个的新增读数**跟着输入变**（防"probe 直接 return 常量"）。
    #[test]
    fn the_new_read_back_values_track_the_written_state() {
        let wiring = RootWiring::assemble_demo();

        // TurnManager：换单人名单 ⇒ 第一次 rotate 拿到的就是那一个
        {
            let turn = wiring.turn_manager().unwrap();
            let mut announced = Vec::new();
            {
                let t = turn.borrow();
                let mut data = t.data.lock().unwrap();
                data.mode = TurnMode::SequentialTurns;
                data.order = vec![9110];
                data.current = 0;
                data.players.insert(
                    9110,
                    TurnHolder {
                        soldiers: vec![9111],
                        current: 0,
                    },
                );
                data.rotate(|_| true, |pid, sid| announced.push((pid, sid)));
            }
            assert_eq!(announced, vec![(9110, 9111)]);
            assert!(turn.borrow().is_on_turn(9111));
            turn.borrow_mut()
                .handle_entity_removed_event(&GraphwarEvent::EntityRemoved(
                    ge::EntityRemovedEvent { entity_id: 9110 },
                ));
            assert!(!turn.borrow().data.lock().unwrap().players.contains_key(&9110));
        }
        // ModeManager：换一个模式，读回来的就是那个
        {
            let mode = wiring.mode_manager().unwrap();
            let mut m = mode.borrow_mut();
            let before = m.axis_mode;
            m.set_axis_mode(AxisMode::OnlyMain);
            assert_eq!(m.axis_mode, AxisMode::OnlyMain);
            m.set_axis_mode(before);
            assert_eq!(m.axis_mode, before);
        }
        // EffectManager：换 start_tick，到期时刻跟着变
        {
            let ef = wiring.effect_manager().unwrap();
            let mut f = ef.borrow_mut();
            f.add_effect(9112, [1.0, 1.0], EffectType::Death, 40);
            let clock = wiring.tick_handler().unwrap();
            for (now, live) in [(3639, true), (3640, false)] {
                clock.borrow_mut().current_tick = now;
                f.tick();
                assert_eq!(f.get_effect(9112).is_some(), live);
            }
        }
    }

    // -----------------------------------------------------------------------
    // 事件通道（任务 42）：`KernelBus` 的三条性质
    // -----------------------------------------------------------------------

    /// 那条队列是**共享**的：总线手里的 `Rc` 与容器里 `PlanePosManager` 手里的是同一个
    /// （原版：`GraphwarGameClient` 造一条、其余 manager 共享，`src/graphwar_event_queue.rs`）。
    #[test]
    fn the_bus_and_the_plane_pos_manager_share_one_queue() {
        uninstall_kernel_bus();
        let bus = install_kernel_bus();
        let queue = bus.borrow().queue();
        let slot = bus.borrow().wiring().plane_pos_manager().expect("PlanePosManager");
        assert!(Rc::ptr_eq(&queue, &slot.borrow().event_queue));
        // 幂等：第二次拿到的是同一个对象
        let again = install_kernel_bus();
        assert!(Rc::ptr_eq(&bus, &again));
        uninstall_kernel_bus();
        assert!(kernel_bus().is_none());
    }

    /// 生产 → 队列 → 投递：`set_position`（x86 `0x3c64c0`）发的那条 `PosInfo`(26)
    /// 只有**订阅了**才投递给本地订阅者（原版 `process_events`，arm64 `0x486970`）。
    #[test]
    fn pos_info_reaches_the_subscriber_after_pump() {
        uninstall_kernel_bus();
        let bus = install_kernel_bus();

        assert!(bus.borrow().set_position(77, [1.5, -2.5, 0.5]));
        assert_eq!(bus.borrow().positions(), vec![(77u32, [1.5, -2.5, 0.5])]);
        assert_eq!(bus.borrow().queue_len(), 1, "set_position 发一条");

        // 没订阅 ⇒ 投递 0 条（照原版：订阅表里没有的不调）
        assert!(bus.borrow_mut().pump().is_empty());
        assert_eq!(bus.borrow().queue_len(), 0, "队列被取走");

        // 订阅之后同一条路径 ⇒ 投递 1 条，tag = 26
        assert!(bus.borrow_mut().subscribe("pos_info_event"));
        assert_eq!(bus.borrow().subscriber_count("pos_info_event"), 1);
        assert!(!bus.borrow_mut().subscribe("没有这条事件"));
        assert!(bus.borrow().set_position(78, [0.0, 0.0, 1.0]));
        let delivered = bus.borrow_mut().pump();
        assert_eq!(delivered, vec![Event::PosInfo]);
        assert_eq!(delivered[0].wire_tag(), 26);
        assert_eq!(bus.borrow().delivered(), &[Event::PosInfo]);
        assert_eq!(bus.borrow().pumps(), 2, "第一次（没订阅）也算一次 pump");
        uninstall_kernel_bus();
    }

    /// 三张外观表：`set_*_graphics`（x86 `0x468c70`/`0x468b60`/`0x468a50`）各自发
    /// 51 / 53 / 55，键是**实体 id**（`protocol.rs` 的字段名就是 `entity_id`）。
    #[test]
    fn graphics_setters_emit_the_three_info_events() {
        uninstall_kernel_bus();
        let bus = install_kernel_bus();
        for name in [
            "skin_graphics_info_event",
            "face_graphics_info_event",
            "hat_graphics_info_event",
        ] {
            assert!(bus.borrow_mut().subscribe(name), "{name} 必须在 0x3d38f0 的表里");
        }

        assert!(bus.borrow().set_graphics(GraphicsKind::Skin, 229, "target"));
        assert!(bus.borrow().set_graphics(GraphicsKind::Face, 229, "no_face"));
        assert!(bus.borrow().set_graphics(GraphicsKind::Hat, 229, "no_hat"));

        assert_eq!(bus.borrow().graphics(GraphicsKind::Skin), vec![(229u32, "target".to_string())]);
        assert_eq!(bus.borrow().graphics(GraphicsKind::Face), vec![(229u32, "no_face".to_string())]);
        assert_eq!(bus.borrow().graphics(GraphicsKind::Hat), vec![(229u32, "no_hat".to_string())]);

        let delivered = bus.borrow_mut().pump();
        assert_eq!(
            delivered,
            vec![
                Event::SkinGraphicsInfo,
                Event::FaceGraphicsInfo,
                Event::HatGraphicsInfo
            ],
            "三条事件按调用序、判别值 51/53/55"
        );
        assert_eq!(
            delivered.iter().map(|e| e.wire_tag()).collect::<Vec<_>>(),
            vec![51, 53, 55]
        );
        uninstall_kernel_bus();
    }
}

// ---------------------------------------------------------------------------
// 7. 验收外壳：把 `0x518400` 的定步循环挂成一个 Godot 类（**scaffold**）
// ---------------------------------------------------------------------------
//
// **这不是原版的东西。** 原版的驱动者是一个节点：引擎 `_process(delta)` →
// `GraphwarRootNode::process`（x86 `0x3a5760`）→ `GraphwarBackend::process`（`0x515dc0`）
// → `GraphwarGameClient::process`（`0x518400`）。本层没有那条节点对象图（节点壳在
// `graphwar_root_node.rs`，播放屏在 `client/src/**` = 禁区），所以这里只做一个
// **验收用的最小外壳**：让 headless 脚本能按帧把 [`KernelBus::drive_frame`] 推起来，
// 并读回"转了几圈 / 泵了几次 / 投递了哪些事件"。
//
// 它复用 [KERNEL_BUS] 那条 thread-local 通道（同一个 [`KernelBus`]、同一个容器、
// 同一台 `GraphwarTickHandler`），所以 `EntityDrawer` 那边读到的 `V`
// （`get_fractional_tick`）与这里 tick 的是**同一个对象**——不是两套时钟。
//
// 时间：`set_elapsed_nanos(ns)` 把 tick handler 的 `now` 覆盖值摆到"安装时刻 + ns"
// （只摆时钟、不碰数据；与 `kernel_set_clock` / `graphwar_plane_class::set_fractional_tick`
// 是同一种**我方接线口**）。不摆的时候读的是真墙钟。

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
mod kernel_process_class {
    use godot::prelude::*;

    use super::{install_kernel_bus, kernel_bus, uninstall_kernel_bus};
    use crate::_scaffold::live_runtime::FrameTicks;
    use crate::graphwar_tick_handler::NANOS_PER_SECOND;

    /// 定步循环的验收外壳（**scaffold**，原版没有这个类；见本节标题下的说明）。
    #[derive(GodotClass)]
    #[class(base = RefCounted)]
    pub struct KernelProcessHost {
        base: Base<RefCounted>,
        /// 最近一次 [`super::KernelBus::drive_frame`] 的计数。
        last: FrameTicks,
        /// 上一次 `set_elapsed_nanos` 摆的值（只是回读用；真值在 tick handler 里）。
        clock_ns: i64,
    }

    #[godot_api]
    impl IRefCounted for KernelProcessHost {
        fn init(base: Base<RefCounted>) -> Self {
            Self { base, last: FrameTicks::default(), clock_ns: 0 }
        }
    }

    #[godot_api]
    impl KernelProcessHost {
        /// 拆掉重装那条通道（**测试用**；每个断言组开局请先调它，拿到干净容器与干净基准点）。
        #[func]
        fn reset(&mut self) -> bool {
            uninstall_kernel_bus();
            install_kernel_bus();
            self.last = FrameTicks::default();
            self.clock_ns = 0;
            true
        }

        /// 订阅一个事件名（= `GraphwarEventHandler::subscribe_to_event` 的登记那一半）。
        #[func]
        fn subscribe(&mut self, name: GString) -> bool {
            match kernel_bus() {
                Some(bus) => bus.borrow_mut().subscribe(name.to_string().as_str()),
                None => false,
            }
        }

        /// 某个事件名上挂了几个订阅者。
        #[func]
        fn subscriber_count(&self, name: GString) -> i64 {
            match kernel_bus() {
                Some(bus) => bus.borrow().subscriber_count(name.to_string().as_str()) as i64,
                None => 0,
            }
        }

        /// 把墙钟摆到"安装时刻 + `ns` 纳秒"（`ns >= 0`）。返回 `false` = 没有通道/tick handler。
        #[func]
        fn set_elapsed_nanos(&mut self, ns: i64) -> bool {
            let Some(bus) = kernel_bus() else { return false };
            let Some(slot) = bus.borrow().wiring().tick_handler() else { return false };
            let ns = ns.max(0) as u64;
            self.clock_ns = ns as i64;
            slot.borrow_mut().set_elapsed_time(std::time::Duration::from_nanos(ns));
            true
        }

        /// 上一次摆到哪儿（纳秒，相对安装时刻）。
        #[func]
        fn elapsed_nanos(&self) -> i64 {
            self.clock_ns
        }

        /// **每帧推一次**：`GraphwarGameClient::process`（`0x518400`）的宿主。
        ///
        /// 返回本帧 `tick()` 转了几圈。`delta` 会被忽略（原版两架构都不读 delta）。
        #[func]
        fn drive_frame(&mut self, delta: f64) -> i64 {
            let Some(bus) = kernel_bus() else { return 0 };
            let out = bus.borrow_mut().drive_frame(delta);
            self.last = out;
            out.ticks as i64
        }

        /// 本帧 `get_time_to_tick()` 被调了几次（应等于 `1 + last_ticks()`）。
        #[func]
        fn last_probes(&self) -> i64 {
            self.last.probes as i64
        }

        /// 本帧 `tick()` 转了几圈。
        #[func]
        fn last_ticks(&self) -> i64 {
            self.last.ticks as i64
        }

        /// 本帧事件泵被调了几次（应等于 `last_ticks()`）。
        #[func]
        fn last_pumps(&self) -> i64 {
            self.last.pumps as i64
        }

        /// `GraphwarGameClient::tick`（`0x518240`）累计被调过几次。
        #[func]
        fn ticks_total(&self) -> i64 {
            match kernel_bus() {
                Some(bus) => bus.borrow().ticks(),
                None => 0,
            }
        }

        /// tick handler 自己的 `current_tick`（`GraphwarTickHandler +0x40`，`tick()` 里 `inc`）。
        #[func]
        fn tick_handler_tick(&self) -> i64 {
            match kernel_bus() {
                Some(bus) => match bus.borrow().wiring().tick_handler() {
                    Some(slot) => slot.borrow().current_tick as i64,
                    None => -1,
                },
                None => -1,
            }
        }

        /// 累计帧数（`drive_frame` 被调过几次）。
        #[func]
        fn frames(&self) -> i64 {
            match kernel_bus() {
                Some(bus) => bus.borrow().frames(),
                None => 0,
            }
        }

        /// 累计 `get_time_to_tick()` 次数（原版实测 = 帧数 + due tick 数）。
        #[func]
        fn probes_total(&self) -> i64 {
            match kernel_bus() {
                Some(bus) => bus.borrow().probes(),
                None => 0,
            }
        }

        /// 累计 `pump()` 次数。
        #[func]
        fn pumps_total(&self) -> i64 {
            match kernel_bus() {
                Some(bus) => bus.borrow().pumps(),
                None => 0,
            }
        }

        /// `GraphwarTickHandler::get_time_to_tick()`（`0x519450`）当前读数，折成纳秒。
        ///
        /// 用它可以读"还欠多少"（例如 2.5 个 tick 追完 2 个之后剩下 `8 333 333`）。
        #[func]
        fn time_to_tick_nanos(&self) -> i64 {
            match kernel_bus() {
                Some(bus) => match bus.borrow().wiring().tick_handler() {
                    Some(slot) => match slot.borrow().get_time_to_tick() {
                        Some(wait) => i64::try_from(wait.as_nanos()).unwrap_or(i64::MAX),
                        // 仅保留 Linux 开发探针的既有返回约定。
                        None => NANOS_PER_SECOND as i64,
                    },
                    None => -1,
                },
                None => -1,
            }
        }

        /// `0x51848e` 的比较立即数（`1e9`），让脚本能对一遍文档里的数。
        #[func]
        fn due_sentinel_nanos(&self) -> i64 {
            NANOS_PER_SECOND as i64
        }

        /// `GraphwarTickHandler::get_fractional_tick()`（`0x519530`）—— `EntityDrawer::draw` 的 `V`。
        #[func]
        fn fractional_tick(&self) -> f64 {
            match kernel_bus() {
                Some(bus) => bus.borrow().fractional_tick(),
                None => -1.0,
            }
        }

        /// 共享队列里还压着几条。
        #[func]
        fn queue_len(&self) -> i64 {
            match kernel_bus() {
                Some(bus) => bus.borrow().queue_len() as i64,
                None => -1,
            }
        }

        /// 已投递给本地订阅者的事件判别值（按投递顺序，`wire_tag`）。
        #[func]
        fn delivered_tags(&self) -> PackedInt64Array {
            let mut out = PackedInt64Array::new();
            if let Some(bus) = kernel_bus() {
                for ev in bus.borrow().delivered() {
                    out.push(ev.wire_tag() as i64);
                }
            }
            out
        }

        /// 已投递的事件条数。
        #[func]
        fn delivered_count(&self) -> i64 {
            match kernel_bus() {
                Some(bus) => bus.borrow().delivered().len() as i64,
                None => -1,
            }
        }
    }
}

// ---------------------------------------------------------------------------
// 8. 单测：`0x518400` 的宿主（**不碰引擎**）
// ---------------------------------------------------------------------------
//
// 真正的引擎侧验收在 `client/tools/process_loop_check.gd`；这里钉住"总线把三件事接对了"。

#[cfg(test)]
mod process_host_tests {
    use super::*;
    use crate::_scaffold::live_runtime::FrameTicks;
    use crate::graphwar_tick_handler::NANOS_PER_TICK;

    /// 把总线的墙钟摆到"基准 + `ns`"（基准 = `install_kernel_bus` 里重锚的安装时刻）。
    fn set_bus_clock_ns(ns: u64) {
        let bus = kernel_bus().expect("总线必须装上");
        let slot = bus.borrow().wiring().tick_handler().expect("TickHandler 取不回来");
        slot.borrow_mut().set_elapsed_time(std::time::Duration::from_nanos(ns));
    }

    /// 不欠账 ⇒ 一帧里一次都不转；`get_time_to_tick` 只调 1 次。
    #[test]
    fn a_frame_with_nothing_due_does_not_tick() {
        uninstall_kernel_bus();
        let bus = install_kernel_bus();
        set_bus_clock_ns(0);
        let out = bus.borrow_mut().drive_frame(0.0);
        assert_eq!(out, FrameTicks { probes: 1, ticks: 0, pumps: 0 });
        assert_eq!(bus.borrow().frames(), 1);
        assert_eq!(bus.borrow().ticks(), 0);
        assert_eq!(bus.borrow().pumps(), 0);
        uninstall_kernel_bus();
    }

    /// **喂 1 秒 ⇒ 恰好 60 个 tick、60 次泵**；`probes = 1 + 60`（`§48.4` 的 52 + 60 同口径）。
    #[test]
    fn one_second_is_sixty_ticks_through_the_bus() {
        uninstall_kernel_bus();
        let bus = install_kernel_bus();
        set_bus_clock_ns(1_000_000_000);
        let out = bus.borrow_mut().drive_frame(0.0);
        assert_eq!((out.ticks, out.pumps, out.probes), (60, 60, 61));
        assert_eq!(bus.borrow().ticks(), 60);
        assert_eq!(bus.borrow().pumps(), 60, "每个 tick 后一次泵");
        let slot = bus.borrow().wiring().tick_handler().expect("TickHandler");
        assert_eq!(slot.borrow().current_tick, 60);
        uninstall_kernel_bus();
    }

    /// **先 tick 后泵**：同一帧里 `tick` 产出的 `TickEvent`（判别值 0）在**这一次**
    /// 泵里就投递出去了。若顺序反了，它要等下一帧的泵 ⇒ 这一帧投递 0 条。
    #[test]
    fn the_pump_sees_the_event_of_the_tick_that_just_ran() {
        uninstall_kernel_bus();
        let bus = install_kernel_bus();
        assert!(bus.borrow_mut().subscribe("tick_event"));
        set_bus_clock_ns(2 * NANOS_PER_TICK as u64 + 1);
        let out = bus.borrow_mut().drive_frame(0.0);
        assert_eq!(out.ticks, 2);
        let tags: Vec<u16> = bus.borrow().delivered().iter().map(|e| e.wire_tag()).collect();
        assert_eq!(tags, vec![0, 0], "两条 TickEvent 都在本帧内投递（先 tick 后泵）");
        uninstall_kernel_bus();
    }

    /// 不订阅 ⇒ 泵照调（`pumps` 涨），但一条也不投递（原版 `process_events` 只调订阅表里有的）。
    #[test]
    fn without_a_subscriber_the_pump_still_runs_but_delivers_nothing() {
        uninstall_kernel_bus();
        let bus = install_kernel_bus();
        set_bus_clock_ns(3 * NANOS_PER_TICK as u64 + 1);
        let out = bus.borrow_mut().drive_frame(0.0);
        assert_eq!(out.ticks, 3);
        assert_eq!(bus.borrow().pumps(), 3);
        assert!(bus.borrow().delivered().is_empty());
        assert_eq!(bus.borrow().queue_len(), 0, "队列照样被取空");
        uninstall_kernel_bus();
    }

    /// **2.5 个 tick ⇒ 转 2 圈，留 0.5**（`time_to_tick` 读回 `8 333 333` ns）。
    #[test]
    fn two_and_a_half_ticks_keep_half_a_tick() {
        uninstall_kernel_bus();
        let bus = install_kernel_bus();
        set_bus_clock_ns(2 * NANOS_PER_TICK as u64 + 8_333_333);
        let out = bus.borrow_mut().drive_frame(0.0);
        assert_eq!((out.ticks, out.pumps), (2, 2));
        let slot = bus.borrow().wiring().tick_handler().expect("TickHandler");
        assert_eq!(slot.borrow().get_time_to_tick(), Some(std::time::Duration::from_nanos(8_333_333)));
        uninstall_kernel_bus();
    }

    /// 多帧之后 `probes == frames + ticks`（原版实测的那条算术）。
    #[test]
    fn probes_are_frames_plus_ticks() {
        uninstall_kernel_bus();
        let bus = install_kernel_bus();
        let mut ns = 0u64;
        for _ in 0..10 {
            ns += 8_333_333; // 半 tick 一帧，末帧恰好落在第 5 个边界。
            set_bus_clock_ns(ns);
            bus.borrow_mut().drive_frame(1.0 / 120.0);
        }
        let (frames, ticks, probes) = {
            let b = bus.borrow();
            (b.frames(), b.ticks(), b.probes())
        };
        assert_eq!(frames, 10);
        assert_eq!(ticks, 4, "第 5 个边界还没有超期");
        set_bus_clock_ns(ns + 1);
        assert_eq!(bus.borrow_mut().drive_frame(0.0).ticks, 1);
        assert_eq!(probes, frames + ticks);
        uninstall_kernel_bus();
    }
}
