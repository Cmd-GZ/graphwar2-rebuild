//! 原版 `src/graphwar_event_queue.rs` —— **全游戏的发件箱**（"为什么它不在 25 个
//! manager 的注册表里"的答案）。
//!
//! ## 定案（2026-11-07，`docs/16-client.md` §30.3）
//!
//! 它**不是 manager**，所以不在 `GraphwarModuleContainer` 那张
//! `HashMap<TypeId, Rc<dyn Any>>` 里（`docs/02-module-map.md` §22）。
//! 它的持有者是 **`GraphwarGameClient`**：
//!
//! ```text
//! graphwarrust::graphwar_game_client::GraphwarGameClient::new +0xcdc
//!     → core::ptr::drop_in_place<core::cell::RefCell<GraphwarEventQueue>>
//!     （drop 路径落在 new 的恐慌清理段里 ⇒ 说明 `Rc<RefCell<GraphwarEventQueue>>`
//!       是 GameClient::new 里构造的局部量）
//! ```
//!
//! 其他持有者需逐一核实。至少 `GraphwarFunctionManager`、`GraphwarPlanePosManager`
//! 和 `FunctionHistoryRecorder` 持有队列 Rc。见各模块构造/析构指令，不能从一个
//! `drop_in_place<Weak<…>>` 符号推及全部管理器。
//!
//! ## 它是"唯一出口"：`add_event` 的调用面
//!
//! arm64 2.0.60 的 `bl` 图里，`GraphwarEventQueue::add_event`（`0x3d7a40`，276 字节）
//! 有 **200 余个**直接调用点，覆盖几乎每个 manager 的每个 `set_*` / `handle_*` /
//! `send_all_info_events`：
//! `graphwar_game_state_manager`（`start_game` / `set_state` / `request_*_mode_change` /
//! `add_soldier_to_player` / `execute_results` / `fire_functions` …）、
//! `graphwar_function_manager`、`graphwar_life_manager`、`graphwar_team_manager`、
//! `graphwar_player_manager`、`graphwar_soldier_manager`、`graphwar_turn_manager`、
//! `graphwar_obstacle_manager`、`graphwar_mode_manager`、`graphwar_color_manager`、
//! `graphwar_graphics_manager`、`graphwar_game_client`、`graphwar_game_server`、
//! `graphwar_remote_event_handler`、`graphwar_setup_control` …
//!
//! ## 主队列与暂存区（观测，Linux 2.0.60）
//!
//! * `0x3d3530` 检查 +0x38，0 时将 72 B 的事件放入 +0x00 的 VecDeque，
//!   1 时追加到 +0x20 的 Vec。`0x3d3630` 只从主队列读。
//! * `0x3d3410` 从 +0x30 读暂存条数，按原顺序逐条克隆（`0x3d34ae`），
//!   追加到主队列后将暂存长度清零并析构原条目（`0x3d34d6..0x3d34ff`）。
//!   它不改缓冲开关，不操作网络。见 `tools/function_manager_oracle.py`。
//! * 构造关卡 `0x4671e1` 经 GOT `0x9baee0` 调用此函数；arm64 `send_buffer`
//!   `0x3d793c` 的直接调用也来自 `generate_level_custom +0x424`。
//!
//! ## 函数清单（arm64 符号，`观测`）
//!
//! `GraphwarEventQueue`: `add_event`、`send_buffer`。没有 `new`、没有 `tick`、
//! 没有 `subscribe_to_events_event_handler` —— 与"manager"的形态（`new` +
//! `subscribe_to_events_event_handler` + `send_all_info_events`）**完全不同**，
//! 这是它不在注册表里的结构性原因。

use std::collections::VecDeque;

use crate::events::Event;

/// 队列中携带完整载荷的事件（不依赖 `crate::graphwar_event`，从而同时兼容 `src/lib.rs` 与
/// `tests/misc_modules.rs` 的 `#[path]` 独立编译），并保留 `TagOnly(Event)` 兼容旧调用方。
#[derive(Debug, Clone, PartialEq)]
pub enum QueuedEvent {
    /// 历史兼容：仅带判别值的无载荷事件。
    TagOnly(Event),
    /// tag 0 `TickEvent`
    TickEvent { current_tick: u32 },
    /// tag 1 `TickRequest`
    TickRequest,
    NewConnectionRequest,
    NewPlayerRequest { connection_id: u32 },
    NewBotRequest { connection_id: u32, level: u32 },
    ChangeTeamRequest { player_id: u32 },
    RemovePlayerRequest { player_id: u32 },
    AddSoldierRequest { player_id: u32 },
    RemoveSoldierRequest { player_id: u32 },
    AxisModeChangeRequest,
    FunctionModeChangeRequest,
    TurnModeChangeRequest,
    TimeModeChangeRequest,
    GameStartRequest,
    GameNameRequest { game_name: String },
    LockRequest { lock: bool },
    ChatMessageRequest { entity_id: u32, message: String },
    /// tag 5 `NewConnection`（客户端接入或服务端开局同步连接通知）
    NewConnection { connection_id: u32 },
    /// tag 6 `ConnectionRemoved`（断开连接或服务端拒绝连接通知）
    ConnectionRemoved { connection_id: u32, reason: Option<String> },
    /// tag 7 `ConnectedToServer`（由下行 `NewConnection`(5) 转换生成）
    ConnectedToServer { connection_id: u32 },
    /// tag 10 `BotAdded`（服务端处理 `NewBotRequest`(9) 后定向回发给请求者）
    BotAdded { connection_id: u32, player_id: u32, level: u32 },
    /// tag 13 `PlayerInfo`
    PlayerInfo { player_id: u32, connection_id: u32 },
    /// tag 14 `EntityRemoved`
    EntityRemoved { entity_id: u32 },
    /// tag 15 `SoldierInfo`
    SoldierInfo { soldier_id: u32, player_id: u32 },
    /// tag 23 `TargetInfo`
    TargetInfo { target_id: u32 },
    /// tag 24 `TeamInfo`
    TeamInfo { entity_id: u32, team: crate::graphwar_team_manager::GraphwarTeam },
    /// tag 25 `RemoveTeam`
    RemoveTeam { entity_id: u32 },
    /// tag 26 `PosInfo`
    PosInfo { entity_id: u32, pos_x: f64, pos_y: f64, radius: f64 },
    /// tag 27 `LifeInfo`
    LifeInfo { entity_id: u32, alive: bool },
    /// tag 28 `LifeQueuedDeath`
    LifeQueuedDeath { entity_id: u32, tick: u32 },
    /// tag 29 `GameNameInfo`
    GameNameInfo { game_name: String },
    /// tag 30 `GameStateInfo`
    GameStateInfo { game_state: crate::turnstate::GameState },
    /// tag 32 `FunctionFireRequest`
    FunctionFireRequest { player_id: u32 },
    /// tag 34 `FunctionUpdateRequest`
    FunctionUpdateRequest { player_id: u32, function: String },

    /// tag 33 `FunctionFire`
    FunctionFire { soldier_id: u32 },
    /// tag 35 `FunctionInfo`
    FunctionInfo { owner_id: u32, function: String, corrected_function: Option<String> },
    /// tag 36 `FunctionActive`
    FunctionActive { owner_id: u32, active_tick: u32 },
    /// tag 37 `FunctionPoints`
    FunctionPoints { owner_id: u32, start_x: f64, start_y: f64, end_x: f64 },
    /// tag 38 `FunctionsCalculated`
    FunctionsCalculated,
    /// tag 39 `ClearObstacles`
    ClearObstacles,
    /// tag 40 `AddObstacle`
    AddObstacle { pos_x: f64, pos_y: f64, radius: f64 },
    /// tag 41 `DestroyObstacle`
    DestroyObstacle { pos_x: f64, pos_y: f64, radius: f64 },
    /// tag 42 `QueueDestroyObstacle`
    QueueDestroyObstacle { pos_x: f64, pos_y: f64, radius: f64, tick: u32 },
    /// tag 43 `TurnInfo`
    TurnInfo { player_id: u32, soldier_id: u32 },
    /// tag 44 `EffectInfo`
    EffectInfo { effect_id: u32, pos_x: f64, pos_y: f64, effect_type: crate::graphwar_effect_manager::EffectType, start_tick: u32 },
    /// tag 45 `AxisModeInfo`
    AxisModeInfo { axis_mode: crate::graphwar_mode_manager::AxisMode },
    /// tag 46 `FunctionModeInfo`
    FunctionModeInfo { function_mode: crate::graphwar_mode_manager::FunctionMode },
    /// tag 47 `TurnModeInfo`
    TurnModeInfo { turn_mode: crate::graphwar_turn_manager::TurnMode },
    /// tag 48 `TimeModeInfo`
    TimeModeInfo { time_mode: crate::graphwar_mode_manager::TimeMode },
    /// tag 49 `EndOfTurnInfo`
    EndOfTurnInfo { end_of_turn_tick: u32, time_mode: crate::graphwar_mode_manager::TimeMode },
    /// tag 50 `SkinGraphicsRequest`
    SkinGraphicsRequest { entity_id: u32, graphics_str: String },
    /// tag 51 `SkinGraphicsInfo`
    SkinGraphicsInfo { entity_id: u32, graphics_str: String },
    /// tag 52 `FaceGraphicsRequest`
    FaceGraphicsRequest { entity_id: u32, graphics_str: String },
    /// tag 53 `FaceGraphicsInfo`
    FaceGraphicsInfo { entity_id: u32, graphics_str: String },
    /// tag 54 `HatGraphicsRequest`
    HatGraphicsRequest { entity_id: u32, graphics_str: String },
    /// tag 55 `HatGraphicsInfo`
    HatGraphicsInfo { entity_id: u32, graphics_str: String },
    /// tag 56 `EntityEffectInfo`
    EntityEffectInfo { entity_id: u32, effect_type: crate::graphwar_effect_manager::EffectType },
    /// tag 57 `TurnLimitInfo`
    TurnLimitInfo { turn_limit: Option<u32> },
    /// tag 58 `TurnCountInfo`
    TurnCountInfo { turn_count: u32 },
    /// tag 59 `NameRequest`
    NameRequest { entity_id: u32, name: String },
    /// tag 60 `NameInfo`
    NameInfo { entity_id: u32, name: String },
    /// tag 61 `ColorInfo`
    ColorInfo { entity_id: u32, r: u8, g: u8, b: u8 },
    /// tag 66 `RankRequest`
    RankRequest { entity_id: u32, rank: Option<u32> },
    /// tag 67 `RankInfo`
    RankInfo { entity_id: u32, rank: Option<u32> },
    /// tag 69 `LockInfo`
    LockInfo { lock: bool },
    /// tag 71 `ChatMessage`
    ChatMessage { entity_id: u32, message: String },
    BanConnectionRequest { player_connection_id: u32, leader_connection_id: u32 },
    ClearBansRequest,
}

impl QueuedEvent {
    /// 对应的 74 变体判别值 [`Event`]。
    pub const fn event(&self) -> Event {
        match self {
            QueuedEvent::TagOnly(ev) => *ev,
            QueuedEvent::TickEvent { .. } => Event::TickEvent,
            QueuedEvent::TickRequest => Event::TickRequest,
            QueuedEvent::NewConnectionRequest => Event::NewConnectionRequest,
            QueuedEvent::NewPlayerRequest { .. } => Event::NewPlayerRequest,
            QueuedEvent::NewBotRequest { .. } => Event::NewBotRequest,
            QueuedEvent::ChangeTeamRequest { .. } => Event::ChangeTeamRequest,
            QueuedEvent::RemovePlayerRequest { .. } => Event::RemovePlayerRequest,
            QueuedEvent::AddSoldierRequest { .. } => Event::AddSoldierRequest,
            QueuedEvent::RemoveSoldierRequest { .. } => Event::RemoveSoldierRequest,
            QueuedEvent::AxisModeChangeRequest => Event::AxisModeChangeRequest,
            QueuedEvent::FunctionModeChangeRequest => Event::FunctionModeChangeRequest,
            QueuedEvent::TurnModeChangeRequest => Event::TurnModeChangeRequest,
            QueuedEvent::TimeModeChangeRequest => Event::TimeModeChangeRequest,
            QueuedEvent::GameStartRequest => Event::GameStartRequest,
            QueuedEvent::GameNameRequest { .. } => Event::GameNameRequest,
            QueuedEvent::LockRequest { .. } => Event::LockRequest,
            QueuedEvent::ChatMessageRequest { .. } => Event::ChatMessageRequest,
            QueuedEvent::NewConnection { .. } => Event::NewConnection,
            QueuedEvent::ConnectionRemoved { .. } => Event::ConnectionRemoved,
            QueuedEvent::ConnectedToServer { .. } => Event::ConnectedToServer,
            QueuedEvent::BotAdded { .. } => Event::BotAdded,
            QueuedEvent::PlayerInfo { .. } => Event::PlayerInfo,
            QueuedEvent::EntityRemoved { .. } => Event::EntityRemoved,
            QueuedEvent::SoldierInfo { .. } => Event::SoldierInfo,
            QueuedEvent::TargetInfo { .. } => Event::TargetInfo,
            QueuedEvent::TeamInfo { .. } => Event::TeamInfo,
            QueuedEvent::RemoveTeam { .. } => Event::RemoveTeam,
            QueuedEvent::PosInfo { .. } => Event::PosInfo,
            QueuedEvent::LifeInfo { .. } => Event::LifeInfo,
            QueuedEvent::LifeQueuedDeath { .. } => Event::LifeQueuedDeath,
            QueuedEvent::GameNameInfo { .. } => Event::GameNameInfo,
            QueuedEvent::GameStateInfo { .. } => Event::GameStateInfo,
            QueuedEvent::FunctionFireRequest { .. } => Event::FunctionFireRequest,
            QueuedEvent::FunctionUpdateRequest { .. } => Event::FunctionUpdateRequest,

            QueuedEvent::FunctionFire { .. } => Event::FunctionFire,
            QueuedEvent::FunctionInfo { .. } => Event::FunctionInfo,
            QueuedEvent::FunctionActive { .. } => Event::FunctionActive,
            QueuedEvent::FunctionPoints { .. } => Event::FunctionPoints,
            QueuedEvent::FunctionsCalculated => Event::FunctionsCalculated,
            QueuedEvent::ClearObstacles => Event::ClearObstacles,
            QueuedEvent::AddObstacle { .. } => Event::AddObstacle,
            QueuedEvent::DestroyObstacle { .. } => Event::DestroyObstacle,
            QueuedEvent::QueueDestroyObstacle { .. } => Event::QueueDestroyObstacle,
            QueuedEvent::TurnInfo { .. } => Event::TurnInfo,
            QueuedEvent::EffectInfo { .. } => Event::EffectInfo,
            QueuedEvent::AxisModeInfo { .. } => Event::AxisModeInfo,
            QueuedEvent::FunctionModeInfo { .. } => Event::FunctionModeInfo,
            QueuedEvent::TurnModeInfo { .. } => Event::TurnModeInfo,
            QueuedEvent::TimeModeInfo { .. } => Event::TimeModeInfo,
            QueuedEvent::EndOfTurnInfo { .. } => Event::EndOfTurnInfo,
            QueuedEvent::SkinGraphicsRequest { .. } => Event::SkinGraphicsRequest,
            QueuedEvent::SkinGraphicsInfo { .. } => Event::SkinGraphicsInfo,
            QueuedEvent::FaceGraphicsRequest { .. } => Event::FaceGraphicsRequest,
            QueuedEvent::FaceGraphicsInfo { .. } => Event::FaceGraphicsInfo,
            QueuedEvent::HatGraphicsRequest { .. } => Event::HatGraphicsRequest,
            QueuedEvent::HatGraphicsInfo { .. } => Event::HatGraphicsInfo,
            QueuedEvent::EntityEffectInfo { .. } => Event::EntityEffectInfo,
            QueuedEvent::TurnLimitInfo { .. } => Event::TurnLimitInfo,
            QueuedEvent::TurnCountInfo { .. } => Event::TurnCountInfo,
            QueuedEvent::NameRequest { .. } => Event::NameRequest,
            QueuedEvent::NameInfo { .. } => Event::NameInfo,
            QueuedEvent::ColorInfo { .. } => Event::ColorInfo,
            QueuedEvent::RankRequest { .. } => Event::RankRequest,
            QueuedEvent::RankInfo { .. } => Event::RankInfo,
            QueuedEvent::LockInfo { .. } => Event::LockInfo,
            QueuedEvent::ChatMessage { .. } => Event::ChatMessage,
            QueuedEvent::BanConnectionRequest { .. } => Event::BanConnectionRequest,
            QueuedEvent::ClearBansRequest => Event::ClearBansRequest,
        }
    }

    /// 客户端连接处理器实际订阅的 24 条请求。单独通道发送的断开消息不在这里。
    pub fn is_client_request(&self) -> bool {
        self.has_payload() && crate::graphwar_event_handler::dispatch_name(self.event()).is_some_and(|name| {
            crate::graphwar_client_connection_handler::FORWARDED_REQUEST_EVENTS.contains(&name)
        })
    }

    /// 对应的线上判别值编号。
    pub const fn wire_tag(&self) -> u16 {
        self.event().wire_tag()
    }

    /// 是否携带完整事件载荷（非 [`QueuedEvent::TagOnly`]）。
    pub const fn has_payload(&self) -> bool {
        !matches!(self, QueuedEvent::TagOnly(_))
    }
}

/// 出站事件缓冲。
///
/// 原版 `GraphwarEventQueue`（Windows 符号 `add_event` / `get_event` / `send_buffer` /
/// `clear_buffer`）内部由主队列 `VecDeque<GraphwarEvent>`、暂存缓冲 `Vec<GraphwarEvent>` 与
/// `buffering: bool` 组成。探针可用 [`Self::drain_tags`] 读取主队列的判别值。
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarEventQueue {
    queue: VecDeque<QueuedEvent>,
    staged: Vec<QueuedEvent>,
    buffering: bool,
}

impl From<Event> for QueuedEvent {
    fn from(event: Event) -> Self {
        Self::TagOnly(event)
    }
}

impl GraphwarEventQueue {
    pub fn new() -> Self {
        Self {
            queue: VecDeque::new(),
            staged: Vec::new(),
            buffering: false,
        }
    }

    /// Linux 0x3d3530。探针还可只传判别值 [`Event`]。
    pub fn add_event(&mut self, event: impl Into<QueuedEvent>) {
        let entry = event.into();
        if self.buffering {
            self.staged.push(entry);
        } else {
            self.queue.push_back(entry);
        }
    }

    pub fn add_payload_event(&mut self, event: QueuedEvent) {
        self.add_event(event);
    }

    /// 切换是否暂存到 `staged` 缓冲（对应原版 `buffering` 标志位）。
    pub fn set_buffering(&mut self, buffering: bool) {
        self.buffering = buffering;
    }

    pub fn is_buffering(&self) -> bool {
        self.buffering
    }

    /// Linux 0x3d3410。按暂存顺序克隆到主队尾，然后释放暂存事件，保留容量与开关。
    pub fn send_buffer(&mut self) {
        for entry in &self.staged {
            self.queue.push_back(entry.clone());
        }
        self.clear_buffer();
    }

    /// 若当前写入端（`buffering` 为真时取 `staged` 尾部，否则取主队列尾部）恰好为
    /// `QueuedEvent::TagOnly(tag)`，则就地升级为携带完整载荷的 `replacement` 并返回 `true`。
    ///
    /// 兼容旧的纯 tag 探针，
    /// 避免重复入队或残留无法被 `get_event` / `drain_payload_events` 消费的孤立 `TagOnly` 项。
    pub fn upgrade_last_tag_only(&mut self, tag: Event, replacement: QueuedEvent) -> bool {
        let slot = if self.buffering {
            self.staged.last_mut()
        } else {
            self.queue.back_mut()
        };
        if let Some(entry) = slot {
            if *entry == QueuedEvent::TagOnly(tag) {
                *entry = replacement;
                return true;
            }
        }
        false
    }

    /// 清空暂存缓冲（对应原版 `GraphwarEventQueue::clear_buffer`）。
    pub fn clear_buffer(&mut self) {
        self.staged.clear();
    }

    /// 暂存缓冲当前条数。
    pub fn staged_len(&self) -> usize {
        self.staged.len()
    }

    /// 对应原版 `GraphwarEventQueue::get_event`：按 FIFO 弹出队首携带完整载荷的 [`QueuedEvent`]。
    ///
    /// 若队列头部混有历史只带 tag 的条目，会跳过并保留那些 tag 条目，只弹出首条完整载荷事件。
    pub fn get_event(&mut self) -> Option<QueuedEvent> {
        let pos = self.queue.iter().position(QueuedEvent::has_payload)?;
        self.queue.remove(pos)
    }

    /// 按 FIFO 弹出队首条目（无论仅 tag 还是完整载荷）。
    pub fn pop_entry(&mut self) -> Option<QueuedEvent> {
        self.queue.pop_front()
    }

    /// 整批取走所有条目（保留完整载荷与 FIFO 顺序）。
    pub fn drain_entries(&mut self) -> Vec<QueuedEvent> {
        self.queue.drain(..).collect()
    }

    /// 整批取走主队列中所有携带完整载荷的 [`QueuedEvent`]（保留 FIFO 顺序；不丢失仅 tag 条目）。
    pub fn drain_payload_events(&mut self) -> Vec<QueuedEvent> {
        let mut out = Vec::new();
        let mut remaining = VecDeque::new();
        while let Some(entry) = self.queue.pop_front() {
            if entry.has_payload() {
                out.push(entry);
            } else {
                remaining.push_back(entry);
            }
        }
        self.queue = remaining;
        out
    }

    /// 历史兼容入口：整批取走主队列所有事件的判别值 [`Event`]（包含完整载荷事件的对应判别值）。
    pub fn drain_tags(&mut self) -> Vec<Event> {
        self.queue.drain(..).map(|entry| entry.event()).collect()
    }

    /// 清空主队列与暂存缓冲。
    pub fn clear(&mut self) {
        self.queue.clear();
        self.staged.clear();
    }

    /// 主队列中的事件总数（含仅 tag 与完整载荷条目）。
    pub fn len(&self) -> usize {
        self.queue.len()
    }

    /// 主队列中携带完整载荷的事件数。
    pub fn payload_len(&self) -> usize {
        self.queue.iter().filter(|e| e.has_payload()).count()
    }

    pub fn is_empty(&self) -> bool {
        self.queue.is_empty()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn queue_layout_and_buffering_flag_match_linux() {
        use std::mem::{offset_of, size_of};

        assert_eq!(size_of::<GraphwarEventQueue>(), 64);
        assert_eq!(offset_of!(GraphwarEventQueue, queue), 0);
        assert_eq!(offset_of!(GraphwarEventQueue, staged), 0x20);
        assert_eq!(offset_of!(GraphwarEventQueue, buffering), 0x38);
    }

    #[test]
    fn payload_events_round_trip_in_fifo_order() {
        let mut q = GraphwarEventQueue::new();
        q.add_payload_event(QueuedEvent::ConnectedToServer { connection_id: 228 });
        q.add_payload_event(QueuedEvent::EntityRemoved { entity_id: 230 });
        q.add_payload_event(QueuedEvent::ChatMessage {
            entity_id: 229,
            message: "glhf".to_string(),
        });

        assert_eq!(q.len(), 3);
        assert_eq!(q.payload_len(), 3);
        assert_eq!(
            q.get_event(),
            Some(QueuedEvent::ConnectedToServer { connection_id: 228 })
        );
        assert_eq!(
            q.drain_payload_events(),
            vec![
                QueuedEvent::EntityRemoved { entity_id: 230 },
                QueuedEvent::ChatMessage {
                    entity_id: 229,
                    message: "glhf".to_string(),
                },
            ]
        );
        assert!(q.is_empty());
    }

    #[test]
    fn mixed_tag_and_payload_entries_preserve_backward_compat() {
        let mut q = GraphwarEventQueue::new();
        q.add_event(Event::PosInfo);
        q.add_payload_event(QueuedEvent::EntityRemoved { entity_id: 77 });
        q.add_event(Event::TickEvent);

        assert_eq!(q.len(), 3);
        assert_eq!(q.payload_len(), 1);
        assert_eq!(
            q.drain_tags(),
            vec![Event::PosInfo, Event::EntityRemoved, Event::TickEvent]
        );
        assert!(q.is_empty());
    }

    #[test]
    fn buffering_stages_until_flush_or_clear() {
        let mut q = GraphwarEventQueue::new();
        q.set_buffering(true);
        q.add_payload_event(QueuedEvent::EntityRemoved { entity_id: 9 });
        assert!(q.is_empty());
        assert_eq!(q.staged_len(), 1);

        q.clear_buffer();
        assert_eq!(q.staged_len(), 0);

        q.add_payload_event(QueuedEvent::ConnectedToServer { connection_id: 12 });
        q.send_buffer();
        assert_eq!(q.staged_len(), 0);
        assert_eq!(q.len(), 1);
        assert_eq!(
            q.get_event(),
            Some(QueuedEvent::ConnectedToServer { connection_id: 12 })
        );
    }

    #[test]
    fn upgrade_last_tag_only_works_in_direct_and_buffered_modes() {
        let mut q = GraphwarEventQueue::new();
        q.add_event(Event::PosInfo);
        assert!(q.upgrade_last_tag_only(
            Event::PosInfo,
            QueuedEvent::PosInfo {
                entity_id: 7,
                pos_x: 1.5,
                pos_y: -2.0,
                radius: 0.5,
            }
        ));
        assert_eq!(q.len(), 1);
        assert_eq!(q.payload_len(), 1);
        assert_eq!(
            q.drain_payload_events(),
            vec![QueuedEvent::PosInfo {
                entity_id: 7,
                pos_x: 1.5,
                pos_y: -2.0,
                radius: 0.5,
            }]
        );
        assert!(q.is_empty());

        q.set_buffering(true);
        q.add_event(Event::PosInfo);
        assert!(!q.upgrade_last_tag_only(
            Event::LifeInfo,
            QueuedEvent::LifeInfo {
                entity_id: 7,
                alive: true,
            }
        ));
        assert!(q.upgrade_last_tag_only(
            Event::PosInfo,
            QueuedEvent::PosInfo {
                entity_id: 8,
                pos_x: 3.0,
                pos_y: 4.0,
                radius: 0.5,
            }
        ));
        q.send_buffer();
        assert_eq!(
            q.drain_payload_events(),
            vec![QueuedEvent::PosInfo {
                entity_id: 8,
                pos_x: 3.0,
                pos_y: 4.0,
                radius: 0.5,
            }]
        );
        assert!(q.is_empty());
    }

    #[test]
    fn c2s_structured_events_round_trip_and_keep_tag_compat() {
        let mut q = GraphwarEventQueue::new();
        let ev_conn = QueuedEvent::NewConnection { connection_id: 11 };
        let ev_drop_reason = QueuedEvent::ConnectionRemoved {
            connection_id: 12,
            reason: Some("Incompatible version".to_string()),
        };
        let ev_drop_none = QueuedEvent::ConnectionRemoved {
            connection_id: 13,
            reason: None,
        };
        let ev_bot = QueuedEvent::BotAdded {
            connection_id: 11,
            player_id: 201,
            level: 4,
        };

        assert_eq!(ev_conn.event(), Event::NewConnection);
        assert_eq!(ev_conn.wire_tag(), 5);
        assert!(ev_conn.has_payload());
        assert_eq!(ev_drop_reason.event(), Event::ConnectionRemoved);
        assert_eq!(ev_drop_reason.wire_tag(), 6);
        assert!(ev_drop_reason.has_payload());
        assert_eq!(ev_drop_none.event(), Event::ConnectionRemoved);
        assert_eq!(ev_bot.event(), Event::BotAdded);
        assert_eq!(ev_bot.wire_tag(), 10);
        assert!(ev_bot.has_payload());

        q.add_payload_event(ev_conn.clone());
        q.add_payload_event(ev_drop_reason.clone());
        q.add_payload_event(ev_drop_none.clone());
        q.add_payload_event(ev_bot.clone());
        assert_eq!(q.len(), 4);
        assert_eq!(q.payload_len(), 4);
        assert_eq!(
            q.drain_payload_events(),
            vec![ev_conn.clone(), ev_drop_reason.clone(), ev_drop_none.clone(), ev_bot.clone()]
        );

        q.add_payload_event(ev_conn);
        q.add_payload_event(ev_drop_none);
        q.add_payload_event(ev_bot);
        assert_eq!(
            q.drain_tags(),
            vec![Event::NewConnection, Event::ConnectionRemoved, Event::BotAdded]
        );
        assert!(q.is_empty());
    }
}
