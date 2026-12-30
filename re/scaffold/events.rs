//! 事件编号对照表（`docs/07-protocol.md` §2）。实际队列与回调使用 `GraphwarEvent`。
//!
//! ## 判别值从哪来
//!
//! `0x3d38f0`（`graphwar_event_handler.rs`）是「事件名 → 判别值」的分派器：先按
//! `len(name) - 10` 查 25 项跳表 `0x1be9c8`，再在每条长度分支里做逐字节相等比较
//! （两条 `pcmpeqb`；短名字走 `movabs` + `xor` 的整数比较；len = 34 走 `memcmp`），
//! 命中后把判别值 `mov $N,%ebx`。72 条名字全部解出，两道自校验都过：
//!
//! 1. 每个相等测试的字节区间并集**恰好铺满** `[0, len)`（72/72，无空洞无冲突）；
//! 2. 17 条会顺手拼一个 `Event` 前缀的分支里，写进 `+0` 的 tag word
//!    `0x8000000000000000 | N` 与 `%ebx` **完全相等**（17/17）。
//!
//! 复现命令为 `.reference/venv/bin/python re/tools/event_tags.py`。各平台动态投递见
//! `re/tools/event_handler_oracle.py` 与 `docs/06-verification.md` §109。
//!
//! ## ⚠️ 旧版本的「顺序 = `.rodata` 变体名表的位置」是错的
//!
//! 本文件此前把 `.rodata` 里一段**连续**的变体名
//! （`TickRequest TickReply Subscribe NewConnectionRequest …`）当成判别值顺序。
//! 实测两者**不一致**，而且差的不是同一个常数：
//!
//! | 变体 | 旧编号（串里的位置） | 实测判别值 |
//! |---|---|---|
//! | `PlayerInfo` | 10 | **13** |
//! | `EntityRemoved` | 11 | **14** |
//! | `SoldierInfo` | 12 | **15** |
//! | `FunctionPoints` | 31 | **37** |
//! | `FunctionsCalculated` | 32 | **38** |
//!
//! 原因是那段串**本身不全**：它没有 `TickEvent`、`NewPlayerRequest`、`BotAdded`、
//! `TeamInfo`、`LifeInfo`、`TurnInfo`、`GameStartRequest`、`Skin/Face/HatGraphicsInfo`、
//! `EntityEffectInfo`、`NameInfo`、`ClearBansRequest` 等变体，所以「位置」根本不是编号。
//! **旧编号整体作废**；`tests/events.rs` 原先那两条「连续 0..=32」的断言也一起作废。
//!
//! ## 事件编号仅供内部查询
//!
//! 线上与回放都用 serde 的外部标签 JSON（`{"NameInfo":{…}}`），见 `docs/07-protocol.md` §1。
//!
//! ## 枚举现在是完整的 74 个（2026-11-07 收口）
//!
//! **`enum Event` 恰好 74 个变体，判别值 `0..=73`，一个不缺。**
//! 曾经缺的 `63` / `65` 已定死：`GameHeartbeat = 63`、`VersionInfo = 65`。
//!
//! 两条**独立机制**互校（`docs/07-protocol.md` §2，各 72/72 全中）：
//! ① x86 侧 `.data.rel.ro 0x961608` 的 serde `VARIANTS` 表（长度 74 来自
//!    `unknown_variant` 的 `mov ecx,0x4a`；元素 `(ptr,len)` 全在 `R_X86_64_RELATIVE` 里，
//!    **文件里是 0**，所以直读/`strings` 都拿不到）；
//! ② arm64 未 strip 侧 `GraphwarEvent::serialize`(`0x4695ac`) 的**按判别值索引的跳转表**
//!    (`0x19e770`，74 格)，`[63]` 臂写 `"GameHeartbeat"`、`[65]` 臂写 `"VersionInfo"`。
//!
//! **旧写法作废**：曾说"`enum Event` 至少有 75 个变体"并把 `0x800000000000004a`(74)
//! 当成第 75 个。实际 `0x3d37e8` 比到这个值就结束派发，解码失败也会返回同一首字。

//! `graphwar_event` 定义载荷与逻辑编号，`graphwar_event_handler` 负责按订阅名查找。
//! 本文件保留旧工具的公开路径和按编号排序的检查表。

use crate::graphwar_event_handler::GraphwarEventHandler;
pub use crate::graphwar_event::Event;
pub use crate::graphwar_event_handler::DISPATCH_NAME_TAGS;
pub use crate::graphwar_game_info::GameInfo;

/// Empty test payload, independent of the host and subscription constructors.
impl Default for GameInfo {
    fn default() -> Self {
        Self {
            room_name: String::new(),
            game_state: crate::graphwar_game_state_manager::GraphwarGameState::Connecting,
            current_player_count: 0,
            address: std::net::SocketAddr::from(([0, 0, 0, 0], 0)),
            axis_mode: crate::graphwar_mode_manager::AxisMode::NoAxis,
            function_mode: crate::graphwar_mode_manager::FunctionMode::NormalFunction,
            turn_mode: crate::graphwar_turn_manager::TurnMode::SequentialTurns,
            time_mode: crate::graphwar_mode_manager::TimeMode::Timer30s,
            locked: false,
        }
    }
}

/// Number of serialized fields in [`GameInfo`].
pub const GAME_INFO_FIELD_COUNT: usize = 9;

/// Serialized JSON field names of [`GameInfo`] in declaration order.
pub const GAME_INFO_FIELDS: [&str; GAME_INFO_FIELD_COUNT] = [
    "room_name",
    "game_state",
    "current_player_count",
    "address",
    "axis_mode",
    "function_mode",
    "turn_mode",
    "time_mode",
    "locked",
];

/// Number of event variants addressable by subscription name (`GameHeartbeat` and `VersionInfo` are unnamed).
pub const NAMED_VARIANT_COUNT: usize = 72;

impl Event {
    /// Looks up the logical [`Event`] tag for a snake_case subscription name.
    pub fn from_dispatch_name(name: &str) -> Option<Event> {
        DISPATCH_NAME_TAGS
            .iter()
            .find(|(n, _)| *n == name)
            .map(|(_, e)| *e)
    }
}

/// Returns the snake_case subscription name corresponding to `event`, if one exists.
pub fn dispatch_name(event: Event) -> Option<&'static str> {
    DISPATCH_NAME_TAGS
        .iter()
        .find(|(_, e)| *e == event)
        .map(|(name, _)| *name)
}

impl std::fmt::Debug for GraphwarEventHandler {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("GraphwarEventHandler")
            .field("subscribers", &self.subscribers())
            .finish_non_exhaustive()
    }
}

/// `enum Event` 的**全部 74 个变体**，按判别值升序（2026-11-07 定死，`docs/07-protocol.md` §2）。
///
/// 用途：不经过 `DISPATCH_NAME_TAGS` 也能校验"某个判别值是否存在于枚举里"——
/// 这很重要，因为 `GameHeartbeat`(63) 与 `VersionInfo`(65) **没有** `*_event` 派发名。
pub const ALL_VARIANTS: [Event; VARIANT_COUNT] = [
    Event::TickEvent, Event::TickRequest, Event::TickReply, Event::Subscribe,
    Event::NewConnectionRequest, Event::NewConnection, Event::ConnectionRemoved, Event::ConnectedToServer,
    Event::NewPlayerRequest, Event::NewBotRequest, Event::BotAdded, Event::ChangeTeamRequest,
    Event::RemovePlayerRequest, Event::PlayerInfo, Event::EntityRemoved, Event::SoldierInfo,
    Event::AddSoldierRequest, Event::RemoveSoldierRequest, Event::AxisModeChangeRequest, Event::FunctionModeChangeRequest,
    Event::TurnModeChangeRequest, Event::TimeModeChangeRequest, Event::GameNameRequest, Event::TargetInfo,
    Event::TeamInfo, Event::RemoveTeam, Event::PosInfo, Event::LifeInfo,
    Event::LifeQueuedDeath, Event::GameNameInfo, Event::GameStateInfo, Event::GameStartRequest,
    Event::FunctionFireRequest, Event::FunctionFire, Event::FunctionUpdateRequest, Event::FunctionInfo,
    Event::FunctionActive, Event::FunctionPoints, Event::FunctionsCalculated, Event::ClearObstacles,
    Event::AddObstacle, Event::DestroyObstacle, Event::QueueDestroyObstacle, Event::TurnInfo,
    Event::EffectInfo, Event::AxisModeInfo, Event::FunctionModeInfo, Event::TurnModeInfo,
    Event::TimeModeInfo, Event::EndOfTurnInfo, Event::SkinGraphicsRequest, Event::SkinGraphicsInfo,
    Event::FaceGraphicsRequest, Event::FaceGraphicsInfo, Event::HatGraphicsRequest, Event::HatGraphicsInfo,
    Event::EntityEffectInfo, Event::TurnLimitInfo, Event::TurnCountInfo, Event::NameRequest,
    Event::NameInfo, Event::ColorInfo, Event::GameInfo, Event::GameHeartbeat,
    Event::GameRemoved, Event::VersionInfo, Event::RankRequest, Event::RankInfo,
    Event::LockRequest, Event::LockInfo, Event::ChatMessageRequest, Event::ChatMessage,
    Event::BanConnectionRequest, Event::ClearBansRequest,
];

/// 检查表包含的逻辑编号总数。
pub const VARIANT_COUNT: usize = 74;
