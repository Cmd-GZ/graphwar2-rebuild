//! `graphwar_event_handler.rs`：**事件名 → 判别值**的分派层（原版 `GraphwarEventHandler`）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **ELF vaddr**（Ghidra/REA 的反编译地址 = 本地址 + `0x100000`）。
//!
//! # 1. 为什么这个文件存在（边界证据）
//!
//! 本模块此前**没有同名文件**，内容混在 `src/events.rs`（`enum Event` + 本文件那张表 + `GameInfo`）。
//! T24 的逐函数边界审计（[`docs/06-verification.md`](../../docs/06-verification.md) (6-74)、
//! `fixtures/boundary_audit.tsv`）按 `panic::Location` 硬归属，判出两条 `mismatch`：
//!
//! | 地址 | 符号名（`fixtures/name_to_addr_v2.tsv` 三向匹配的真名） | `panic::Location` 主文件 | 锚点（原版行号） |
//! |---|---|---|---|
//! | `0x3d3630` | `GraphwarEventHandler::process_events` | `src/graphwar_event_handler.rs` | 1（`:467`） |
//! | `0x3d38f0` | `GraphwarEventHandler::subscribe_to_event` | 同上 | 3（`:396 :407 :454`） |
//!
//! 单模块、一边倒 ⇒ `AGENTS.md` §1.4「**文件名就是证据**」：原版有这个模块，我们就要有这个同名
//! `.rs`。本文件即按该证据从 `src/events.rs` 切出来的落点（T30 / `task-27`，2026-11-26）。
//!
//! # 2. 我方在这两个函数上有什么、没有什么
//!
//! | 原版函数 | 我方状态 | 落在哪 |
//! |---|---|---|
//! | `0x3d38f0` `subscribe_to_event`（名字 → 判别值） | **有**（表 + 查表端 + 登记面） | 本文件：`DISPATCH_NAME_TAGS` / `Event::from_dispatch_name` / `NAMED_VARIANT_COUNT` / [`GraphwarEventHandler::subscribe_to_event`] |
//! | `0x3d3630` `process_events`（把发件箱里的事件投给订阅者） | **有落点**（T49 从 `_scaffold` 搬回） | 本文件：[`GraphwarEventHandler::process_events`]；抽象声明是 `src/graphwar_game_client.rs` 的 `EventHost::process_events`（那是 game_client 的 trait） |
//!
//! # 2b. `GraphwarEventHandler` 的订阅表（T49 搬回来的那部分）
//!
//! ⚠️ **T49 之前**：本文件只有"名字 → 判别值"那张表，订阅表与投递泵写在
//! `src/_scaffold/root_wiring.rs` 的 `KernelBus` 里（`KernelBus::subscribe` /
//! `KernelBus::pump`）—— 违反 `AGENTS.md` §1.4「文件名就是证据」（原版这两条函数的
//! `panic::Location` 主文件就是**本文件**）。T36 审计（`docs/06-verification.md` (6-86.4)）把这列为第 ③ 处。
//!
//! **观测**（Linux）。`0x3d3641` 从对象首字取队列 Rc。`0x3d3770..0x3d37e5`
//! 每次弹出一个 72 B 事件并释放 RefCell 写借用，再在 `0x3d3821..0x3d3841` 取枚举判别值。
//! 外表在 +0x08，散列器在 +0x28，桶宽 56 B（`0x3d36a6`）。内表桶宽 24 B，
//! `0x3d3710..0x3d372d` 按占用位遍历、调用虚表 +0x20。Windows 2.0.60 DLL
//! `0x1800813d0` 的析构符号含 `Box<dyn FnMut(&GraphwarEvent)>`。
//! `0x3d4e15` 用全局 `0x9c10c0`（初值 1）的 32 位原子自增旧值作订阅编号。
//!
//! 〔观测〕Windows `new`（RVA 0x136090）接管队列 Rc，建立空表。未知名字走
//! Linux 0x3d469a 的显式 panic（454:17）。各平台二进制复核见
//! `tools/event_handler_oracle.py` 与 `docs/06-verification.md` §109。
//! 〔推断〕外键用 `Discriminant<GraphwarEvent>` 表达。0x3d38f0 依名字构造样本，
//! 其中两条解析 `127.0.0.1:8080`。取判别值后，带析构的样本走 0x3e6830。
//! 被优化掉的标量初值、原始类型别名和原子操作的 Ordering 未知。回调按桶序运行。
//!
//! # 3. 判别值从哪来（`0x3d38f0` 的两道自校验）
//!
//! `0x3d38f0` 先按 `len(name) - 10` 查 25 项跳表 `0x1be9c8`，再在每条长度分支里做逐字节相等
//! 比较（两条 `pcmpeqb`；短名字走 `movabs` + `xor` 的整数比较；len = 34 走 `memcmp`），
//! 命中后把判别值 `mov $N,%ebx`。72 条名字全部解出，两道自校验都过：
//!
//! 1. 每个相等测试的字节区间并集**恰好铺满** `[0, len)`（72/72，无空洞无冲突）；
//! 2. 在 17 条显式写高位标签的分支中，`+0` 的 tag word
//!    `0x8000000000000000 | N` 与 `%ebx` **完全相等**（17/17）。另有 GameInfo 样本首字是空字符串容量。
//!
//! 复现命令为 `.reference/venv/bin/python tools/event_tags.py`，见 `docs/07-protocol.md`。
//!
//! # 4. 判别值不上线（这条仍然成立）
//!
//! 线上走的是 serde 的**外部标签 JSON**（`{"NameInfo":{…}}`），事件被写成 `{变体名: 字段}`。
//! 线上和回放只写变体名与字段，见 `docs/07-protocol.md` §1–2。
//! ⇒ 判别值是**内部保真**（`0x3d38f0` 的分派键），改它**不会**改变任何线格式。
//!
//! # 5. 公开路径
//!
//! `src/events.rs` 仍在 `pub use` 这两个名字，所以 `crate::events::DISPATCH_NAME_TAGS` /
//! `crate::events::NAMED_VARIANT_COUNT` / `Event::from_dispatch_name` 三条老路径**一个字都没变**
//! （调用方零改动，见 `fixtures/boundary_split_plan.txt` §2）。

use std::cell::RefCell;
use std::collections::HashMap;
use std::mem::{discriminant, Discriminant};
use std::rc::Rc;

use crate::events::Event;
use crate::graphwar_effect_manager::EffectType;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_team_manager::GraphwarTeam;
use crate::graphwar_turn_manager::TurnMode;
use crate::turnstate::GameState;

// Linux 0x3d38f0 uses a name-specific prototype to obtain a discriminant.
// Optimized-out scalar fields are placeholders. They never reach the queue.
// Keep the introspection table and the typed dispatch path in one declaration.
macro_rules! subscription_names {
    ($($name:literal => $tag:ident, $prototype:expr;)+) => {
        /// The 72 names accepted by subscribe_to_event, ordered by internal discriminant.
        pub const DISPATCH_NAME_TAGS: &[(&str, Event)] = &[
            $(($name, Event::$tag),)+
        ];

        fn subscription_key(name: &str) -> Option<Discriminant<GraphwarEvent>> {
            let prototype = match name {
                $($name => $prototype,)+
                _ => return None,
            };
            Some(discriminant(&prototype))
        }
    };
}

subscription_names! {
    "tick_event" => TickEvent, GraphwarEvent::Tick(ge::TickEvent { current_tick: 0 });
    "tick_request_event" => TickRequest, GraphwarEvent::TickRequest(ge::TickRequestEvent {});
    "tick_reply_event" => TickReply,
        GraphwarEvent::TickReply(ge::TickReplyEvent { current_tick: 0 });
    "subscribe_event" => Subscribe,
        GraphwarEvent::Subscribe(ge::SubscribeEvent {
            subscriber_id: 0,
            subscribed_event_type: String::new(),
        });
    "new_connection_request_event" => NewConnectionRequest,
        GraphwarEvent::NewConnectionRequest(ge::NewConnectionRequestEvent {
            major_version: String::new(),
            minor_version: String::new(),
        });
    "new_connection_event" => NewConnection,
        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 0 });
    "connection_removed_event" => ConnectionRemoved,
        GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: 0,
            reason: None,
        });
    "connected_to_server_event" => ConnectedToServer,
        GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 0 });
    "new_player_request_event" => NewPlayerRequest,
        GraphwarEvent::NewPlayerRequest(ge::NewPlayerRequestEvent { connection_id: 0 });
    "new_bot_request_event" => NewBotRequest,
        GraphwarEvent::NewBotRequest(ge::NewBotRequestEvent { connection_id: 0, level: 0 });
    "bot_added_event" => BotAdded,
        GraphwarEvent::BotAdded(ge::BotAddedEvent { connection_id: 0, player_id: 0, level: 0 });
    "change_team_request_event" => ChangeTeamRequest,
        GraphwarEvent::ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id: 0 });
    "remove_player_request_event" => RemovePlayerRequest,
        GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id: 0 });
    "player_info_event" => PlayerInfo,
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent { player_id: 0, connection_id: 0 });
    "entity_removed_event" => EntityRemoved,
        GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 0 });
    "soldier_info_event" => SoldierInfo,
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent { soldier_id: 0, player_id: 0 });
    "add_soldier_request_event" => AddSoldierRequest,
        GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id: 0 });
    "remove_soldier_request_event" => RemoveSoldierRequest,
        GraphwarEvent::RemoveSoldierRequest(ge::RemoveSoldierRequestEvent { player_id: 0 });
    "axis_mode_change_request_event" => AxisModeChangeRequest,
        GraphwarEvent::AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {});
    "function_mode_change_request_event" => FunctionModeChangeRequest,
        GraphwarEvent::FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {});
    "turn_mode_change_request_event" => TurnModeChangeRequest,
        GraphwarEvent::TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {});
    "time_mode_change_request_event" => TimeModeChangeRequest,
        GraphwarEvent::TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {});
    "game_name_request_event" => GameNameRequest,
        GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent { game_name: String::new() });
    "target_info_event" => TargetInfo,
        GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id: 0 });
    "team_info_event" => TeamInfo,
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id: 0, team: GraphwarTeam::Team1 });
    "remove_team_event" => RemoveTeam,
        GraphwarEvent::RemoveTeam(ge::RemoveTeamEvent { entity_id: 0 });
    "pos_info_event" => PosInfo,
        GraphwarEvent::PosInfo(ge::PosInfoEvent { entity_id: 0, pos_x: 0.0, pos_y: 0.0, radius: 0.0 });
    "life_info_event" => LifeInfo,
        GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 0, alive: false });
    "life_queued_death_event" => LifeQueuedDeath,
        GraphwarEvent::LifeQueuedDeath(ge::LifeQueuedDeathEvent { entity_id: 0, tick: 0 });
    "game_name_info_event" => GameNameInfo,
        GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent { game_name: String::new() });
    "game_state_info_event" => GameStateInfo,
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::Connecting });
    "game_start_request_event" => GameStartRequest,
        GraphwarEvent::GameStartRequest(ge::GameStartRequestEvent {});
    "function_fire_request_event" => FunctionFireRequest,
        GraphwarEvent::FunctionFireRequest(ge::FunctionFireRequestEvent { player_id: 0 });
    "function_fire_event" => FunctionFire,
        GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 0 });
    "function_update_request_event" => FunctionUpdateRequest,
        GraphwarEvent::FunctionUpdateRequest(ge::FunctionUpdateRequestEvent {
            player_id: 0,
            function: String::new(),
        });
    "function_info_event" => FunctionInfo,
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 0,
            function: String::new(),
            corrected_function: None,
        });
    "function_active_event" => FunctionActive,
        GraphwarEvent::FunctionActive(ge::FunctionActiveEvent { owner_id: 0, active_tick: 0 });
    "function_points_event" => FunctionPoints,
        GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id: 0,
            start_x: 0.0,
            start_y: 0.0,
            end_x: 0.0,
        });
    "functions_calculated_event" => FunctionsCalculated,
        GraphwarEvent::FunctionsCalculated(ge::FunctionsCalculatedEvent {});
    "clear_obstacles_event" => ClearObstacles,
        GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {});
    "add_obstacle_event" => AddObstacle,
        GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x: 0.0, pos_y: 0.0, radius: 0.0 });
    "destroy_obstacle_event" => DestroyObstacle,
        GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent {
            pos_x: 0.0,
            pos_y: 0.0,
            radius: 0.0,
        });
    "queue_destroy_obstacle_event" => QueueDestroyObstacle,
        GraphwarEvent::QueueDestroyObstacle(ge::QueueDestroyObstacleEvent {
            pos_x: 0.0,
            pos_y: 0.0,
            radius: 0.0,
            tick: 0,
        });
    "turn_info_event" => TurnInfo,
        GraphwarEvent::TurnInfo(ge::TurnInfoEvent { player_id: 0, soldier_id: 0 });
    "effect_info_event" => EffectInfo,
        GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            effect_id: 0,
            pos_x: 0.0,
            pos_y: 0.0,
            effect_type: EffectType::Explosion,
            start_tick: 0,
        });
    "axis_mode_info_event" => AxisModeInfo,
        GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent { axis_mode: AxisMode::NoAxis });
    "function_mode_info_event" => FunctionModeInfo,
        GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent {
            function_mode: FunctionMode::NormalFunction,
        });
    "turn_mode_info_event" => TurnModeInfo,
        GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent { turn_mode: TurnMode::SequentialTurns });
    "time_mode_info_event" => TimeModeInfo,
        GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent { time_mode: TimeMode::Timer30s });
    "end_of_turn_info_event" => EndOfTurnInfo,
        GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
            end_of_turn_tick: 0,
            time_mode: TimeMode::Timer30s,
        });
    "skin_graphics_request_event" => SkinGraphicsRequest,
        GraphwarEvent::SkinGraphicsRequest(ge::SkinGraphicsRequestEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "skin_graphics_info_event" => SkinGraphicsInfo,
        GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "face_graphics_request_event" => FaceGraphicsRequest,
        GraphwarEvent::FaceGraphicsRequest(ge::FaceGraphicsRequestEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "face_graphics_info_event" => FaceGraphicsInfo,
        GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "hat_graphics_request_event" => HatGraphicsRequest,
        GraphwarEvent::HatGraphicsRequest(ge::HatGraphicsRequestEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "hat_graphics_info_event" => HatGraphicsInfo,
        GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "entity_effect_info_event" => EntityEffectInfo,
        GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
            entity_id: 0,
            effect_type: EffectType::Explosion,
        });
    "turn_limit_info_event" => TurnLimitInfo,
        GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent { turn_limit: None });
    "turn_count_info_event" => TurnCountInfo,
        GraphwarEvent::TurnCountInfo(ge::TurnCountInfoEvent { turn_count: 0 });
    "name_request_event" => NameRequest,
        GraphwarEvent::NameRequest(ge::NameRequestEvent { entity_id: 0, name: String::new() });
    "name_info_event" => NameInfo,
        GraphwarEvent::NameInfo(ge::NameInfoEvent { entity_id: 0, name: String::new() });
    "color_info_event" => ColorInfo,
        GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
            entity_id: 0,
            color: ge::GraphwarColor { r: 0, g: 0, b: 0 },
        });
    "game_info_event" => GameInfo,
        GraphwarEvent::GameInfo(ge::GameInfoEvent {
            game_info: ge::GameInfoPayload { address: "127.0.0.1:8080".parse().unwrap(), ..Default::default() },
        });
    "game_removed_event" => GameRemoved,
        GraphwarEvent::GameRemoved(ge::GameRemovedEvent {
            game_address: "127.0.0.1:8080".parse().unwrap(),
        });
    "rank_request_event" => RankRequest,
        GraphwarEvent::RankRequest(ge::RankRequestEvent { entity_id: 0, rank: None });
    "rank_info_event" => RankInfo,
        GraphwarEvent::RankInfo(ge::RankInfoEvent { entity_id: 0, rank: None });
    "lock_request_event" => LockRequest,
        GraphwarEvent::LockRequest(ge::LockRequestEvent { lock: false });
    "lock_info_event" => LockInfo, GraphwarEvent::LockInfo(ge::LockInfoEvent { lock: false });
    "chat_message_request_event" => ChatMessageRequest,
        GraphwarEvent::ChatMessageRequest(ge::ChatMessageRequestEvent {
            entity_id: 0,
            message: String::new(),
        });
    "chat_message_event" => ChatMessage,
        GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id: 0, message: String::new() });
    "ban_connection_request_event" => BanConnectionRequest,
        GraphwarEvent::BanConnectionRequest(ge::BanConnectionRequestEvent {
            player_connection_id: 0,
            leader_connection_id: 0,
        });
    "clear_bans_request_event" => ClearBansRequest,
        GraphwarEvent::ClearBansRequest(ge::ClearBansRequestEvent {});
}

/// 具名变体的个数（实测口径：`0x3d38f0` 解出 72 条）。
/// **有派发名字**（`*_event`，即 `0x3d38f0` 那张表里出现过的）的变体数 = 72。
///
/// ⚠️ 与 [`crate::events::VARIANT_COUNT`] 不同：`GameHeartbeat`(63) 与 `VersionInfo`(65) **没有**
/// `*_event` 名字、也不进名字分派表（它们只被序列化上线），所以枚举有 74 个、具名派发的只有 72 个。
pub const NAMED_VARIANT_COUNT: usize = 72;

/// `Event` 的**派发名查表端** —— `0x3d38f0` 里那一长串「比名字、命中就 `mov $N,%ebx`」的重建。
///
/// 为什么这个 `impl` 块在本文件而不在 `src/events.rs`：它的唯一证据就是 `0x3d38f0`
/// （`GraphwarEventHandler::subscribe_to_event`）那条函数，`panic::Location` 落在
/// `src/graphwar_event_handler.rs`（见模块文档 §1）。Rust 允许同 crate 的 `impl` 块分居两文件，
/// 所以类型留在 `events.rs`、查表端在这里，而**调用路径 `Event::from_dispatch_name` 不变**。
impl Event {
    /// 探针按 `0x3d38f0` 的 snake_case 订阅名查逻辑编号。实际派发取事件的判别值。
    pub fn from_dispatch_name(name: &str) -> Option<Event> {
        DISPATCH_NAME_TAGS
            .iter()
            .find(|(n, _)| *n == name)
            .map(|(_, e)| *e)
    }
}

// ---------------------------------------------------------------------------
// 6. `GraphwarEventHandler` 本体（T49：订阅表 + 投递泵，从 `_scaffold/root_wiring.rs` 搬回）
// ---------------------------------------------------------------------------

type Callback = Box<dyn FnMut(&GraphwarEvent)>;
type Subscribers = HashMap<u32, Callback>;

/// 队列 Rc 和按事件判别值、订阅编号索引的两层散列表。见模块文档 §2b。
#[repr(C)]
#[derive(Default)]
pub struct GraphwarEventHandler {
    queue: Rc<RefCell<GraphwarEventQueue>>,
    subscribers: HashMap<Discriminant<GraphwarEvent>, Subscribers>,
}

impl std::fmt::Debug for GraphwarEventHandler {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("GraphwarEventHandler")
            .field("subscribers", &self.subscribers())
            .finish_non_exhaustive()
    }
}

impl GraphwarEventHandler {
    /// Windows RVA 0x136090。来参已持有队列的强引用。
    pub fn new(queue: Rc<RefCell<GraphwarEventQueue>>) -> Self {
        Self { queue, subscribers: HashMap::new() }
    }

    /// Linux 0x3d38f0。先取判别值和内表，0x3d4e15 才分配本次订阅编号。
    pub fn subscribe_to_event(&mut self, name: &str, callback: Callback) {
        let Some(key) = subscription_key(name) else {
            panic!(); // 0x3d469a, graphwar_event_handler.rs:454:17
        };
        let callbacks = self.subscribers.entry(key).or_default();
        let id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        callbacks.insert(id, callback);
    }

    /// 0x3d3770..0x3d38a4 的单次迭代。先结束队列的写借用，回调可以向同一队列追加。
    /// 将已派发的事件一并交给仍显式消费事件的客户端或服务端。
    pub fn process_next_event(&mut self) -> Option<(GraphwarEvent, bool)> {
        self.process_next_event_if(|_| true)
    }

    /// 观测宿主在派发前可略过建人请求。默认路径接受每条事件。
    pub(crate) fn process_next_event_if(
        &mut self,
        accept: impl Fn(&GraphwarEvent) -> bool,
    ) -> Option<(GraphwarEvent, bool)> {
        loop {
            let entry = self.queue.borrow_mut().get_event()?;
            if accept(&entry) {
                let subscribed = self.dispatch(&entry);
                return Some((entry, subscribed));
            }
        }
    }

    /// 处理已经出队的条目。回调可继续向同一队列追加新事件。
    pub(crate) fn dispatch(&mut self, entry: &GraphwarEvent) -> bool {
        let Some(callbacks) = self.subscribers.get_mut(&discriminant(entry)) else {
            return false;
        };
        for callback in callbacks.values_mut() {
            callback(entry);
        }
        true
    }

    /// 原版 0x3d3630 持续泵送至主队列为空，不动暂存缓冲。
    pub fn process_events(&mut self) {
        loop {
            let Some(event) = self.queue.borrow_mut().get_event() else {
                break;
            };
            self.dispatch(&event);
        }
    }

    /// 以下是探针查询，不参与派发。
    pub fn subscriber_count(&self, name: &str) -> usize {
        subscription_key(name)
            .and_then(|key| self.subscribers.get(&key))
            .map_or(0, Subscribers::len)
    }

    /// 按编号查看注册结果。运行时仍按散列表顺序分发。
    pub fn subscriber_ids(&self, name: &str) -> Vec<u32> {
        let mut ids = subscription_key(name)
            .and_then(|key| self.subscribers.get(&key))
            .map(|callbacks| callbacks.keys().copied().collect::<Vec<_>>())
            .unwrap_or_default();
        ids.sort_unstable();
        ids
    }

    pub fn subscribers(&self) -> Vec<(&'static str, usize)> {
        let mut out: Vec<_> = DISPATCH_NAME_TAGS.iter().filter_map(|&(name, _)| {
            let callbacks = self.subscribers.get(&subscription_key(name)?)?;
            Some((name, callbacks.len()))
        }).collect();
        out.sort_unstable_by_key(|(name, _)| *name);
        out
    }
}

/// 仅用于展示派发名。事件泵直接按判别值查表。
pub fn dispatch_name(event: Event) -> Option<&'static str> {
    DISPATCH_NAME_TAGS.iter().find(|(_, e)| *e == event).map(|(name, _)| *name)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::mem::{offset_of, size_of};

    #[test]
    fn handler_and_subscription_bucket_layout() {
        assert_eq!(size_of::<GraphwarEventHandler>(), 56);
        assert_eq!(offset_of!(GraphwarEventHandler, queue), 0);
        assert_eq!(offset_of!(GraphwarEventHandler, subscribers), 8);
        assert_eq!(size_of::<Discriminant<GraphwarEvent>>(), 8);
        assert_eq!(size_of::<(Discriminant<GraphwarEvent>, Subscribers)>(), 56);
        assert_eq!(size_of::<(u32, Callback)>(), 24);
    }

    #[test]
    fn client_subscriptions_follow_the_linux_construction_order() {
        // The installed vtables in fixtures/manager_callbacks.tsv have size 8.
        // Check the environments stored in the event handler, including live TCP.
        let mut expected = Vec::new();
        for line in include_str!("../fixtures/game_client_truth.jsonl").lines() {
            let slot: serde_json::Value = serde_json::from_str(line).unwrap();
            if slot["op"] != "add" {
                break;
            }
            for sub in slot["subs"].as_array().unwrap() {
                let event = Event::from_dispatch_name(sub[1].as_str().unwrap()).unwrap();
                assert_eq!(event.wire_tag(), sub[0]);
                expected.push((subscription_key(sub[1].as_str().unwrap()).unwrap(), 8));
            }
        }
        assert_eq!(expected.len(), 69);
        for endpoint in [None, Some((std::net::Ipv6Addr::LOCALHOST, 0).into())] {
            let client = crate::graphwar_game_client::GraphwarGameClient::new(endpoint, None);
            let mut actual: Vec<_> = client.event_handler.subscribers.iter()
                .flat_map(|(&tag, bucket)| bucket.iter().map(move |(&id, cb)| {
                    (id, (tag, std::mem::size_of_val(&**cb)))
                }))
                .collect();
            // Other clients can subscribe concurrently. Only compare relative order.
            actual.sort_unstable_by_key(|&(id, _)| id);
            let actual: Vec<_> = actual.into_iter().map(|(_, pair)| pair).collect();
            assert_eq!(actual, expected, "{endpoint:?}");
        }
    }

    #[test]
    fn server_connection_slots_capture_one_weak_each() {
        use crate::graphwar_game_server::GameServerData;
        let mut server = GameServerData::new(Default::default(), Default::default(), Default::default());
        server.assemble(std::net::TcpListener::bind("127.0.0.1:0").unwrap(), false);
        let mut entries: Vec<_> = server.event_handler.subscribers.iter()
            .flat_map(|(&tag, bucket)| bucket.iter().map(move |(&id, cb)| {
                (id, (tag, std::mem::size_of_val(&**cb)))
            }))
            .collect();
        entries.sort_unstable_by_key(|&(id, _)| id);
        let layout: Vec<_> = entries.into_iter().map(|(_, slot)| slot).collect();
        let expected: Vec<_> = include_str!("../fixtures/server_connection_truth.jsonl")
            .lines().take(20).flat_map(|line| {
                let manager: serde_json::Value = serde_json::from_str(line).unwrap();
                manager["subs"].as_array().unwrap().iter()
                    .map(|s| {
                        let name = s[1].as_str().unwrap();
                        assert_eq!(Event::from_dispatch_name(name).unwrap().wire_tag(), s[0]);
                        (subscription_key(name).unwrap(), 8)
                    }).collect::<Vec<_>>()
            }).collect();
        assert_eq!(layout.len(), 88);
        assert_eq!(expected.len(), 79);
        assert_eq!(layout[..79], expected);
    }

    #[test]
    fn callback_can_append_behind_pending_events_in_the_same_pump() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(Rc::clone(&queue));
        let logs = [Rc::new(RefCell::new(Vec::new())), Rc::new(RefCell::new(Vec::new()))];
        for (index, log) in logs.iter().enumerate() {
            let log = Rc::clone(log);
            let queue = Rc::clone(&queue);
            handler.subscribe_to_event("tick_event", Box::new(move |entry| {
                let GraphwarEvent::Tick(ge::TickEvent { current_tick }) = *entry else {
                    panic!("wrong tag");
                };
                log.borrow_mut().push(current_tick);
                if index == 0 && current_tick == 1 {
                    queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 3 }));
                }
            }));
        }
        for current_tick in [1, 2] {
            queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick }));
        }
        queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 4 }));
        queue.borrow_mut().add_event(GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
        assert_eq!(handler.process_observed(), [Event::TickEvent; 4]);
        for log in logs {
            assert_eq!(*log.borrow(), [1, 2, 4, 3]);
        }
        assert!(queue.borrow().is_empty());
    }
}

#[cfg(test)]
mod recorded_removal_order {
    use crate as gw2_rebuild;
    include!("../tests/support/manager_sync.rs");

    #[test]
    fn replay_the_fifteen_linux_callbacks_in_both_observed_orders() {
        exercise(62, |client, order| {
            // Subscriber IDs increase in module registration order. Keep the real
            // hashtable and callbacks, changing only their test-time visitation order.
            let key = super::subscription_key("entity_removed_event").unwrap();
            let callbacks = client.event_handler.subscribers.get_mut(&key).unwrap();
            let mut slots: Vec<_> = order.iter().map(|v| v.as_u64().unwrap()).collect();
            slots.sort_unstable();
            assert_eq!(callbacks.len(), 15);
            assert_eq!(slots.len(), callbacks.len());
            let mut saved = callbacks
                .iter_mut()
                .map(|(&id, callback)| {
                    (
                        id,
                        std::mem::replace(callback, Box::new(|_| unreachable!())),
                    )
                })
                .collect::<Vec<_>>();
            saved.sort_unstable_by_key(|&(id, _)| id);
            let mut by_slot: std::collections::HashMap<_, _> = slots
                .into_iter()
                .zip(saved.into_iter().map(|(_, callback)| callback))
                .collect();
            for (target, slot) in callbacks.values_mut().zip(order) {
                *target = by_slot.remove(&slot.as_u64().unwrap()).unwrap();
            }
            assert!(by_slot.is_empty());
        });
    }
}
