//! 联机事件枚举：判别值**已按真二进制逐条解出**（`docs/114`）。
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
//! 复现：`../.venv/bin/python tools/event_tags.py`。逐条证据地址见 `docs/114` §3
//! 与 `DISPATCH_NAME_TAGS` 的生成口径（那是「拿名字跟常量比」的那条指令）。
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
//! ## 判别值不上线（这条仍然成立）
//!
//! 线上走的是 serde 的**外部标签 JSON**（`{"NameInfo":{…}}`），事件被写成
//! `{变体名: 字段}`。判别值既不出现在线路，也不出现在 replay 里
//! （`docs/96` §4，380 份 replay 佐证）。⇒ 本文件的编号是**内部保真**，
//! 改它**不会**改变任何线格式；补事件仍然只需要「名字 + 字段」。
//!
//! ## 枚举现在是完整的 74 个（2026-11-07 收口）
//!
//! **`enum Event` 恰好 74 个变体，判别值 `0..=73`，一个不缺。**
//! 曾经缺的 `63` / `65` 已定死：`GameHeartbeat = 63`、`VersionInfo = 65`。
//!
//! 两条**独立机制**互校（`docs/07` §5.1，各 72/72 全中）：
//! ① x86 侧 `.data.rel.ro 0x961608` 的 serde `VARIANTS` 表（长度 74 来自
//!    `unknown_variant` 的 `mov ecx,0x4a`；元素 `(ptr,len)` 全在 `R_X86_64_RELATIVE` 里，
//!    **文件里是 0**，所以直读/`strings` 都拿不到）；
//! ② arm64 未 strip 侧 `GraphwarEvent::serialize`(`0x4695ac`) 的**按判别值索引的跳转表**
//!    (`0x19e770`，74 格)，`[63]` 臂写 `"GameHeartbeat"`、`[65]` 臂写 `"VersionInfo"`。
//!
//! **旧写法作废**：曾说"`enum Event` 至少有 75 个变体"并把 `0x800000000000004a`(74)
//! 当成第 75 个——那个常量不在 `GraphwarEvent` 的判别值空间里（是别处的 `HashMap<u64,_>` 键）。

//! ## 2026-11-26（T30 / `task-27`）：本文件只管 `graphwar_event.rs`
//!
//! 逐函数边界审计（`docs/06-verification.md` (6-74)、`fixtures/boundary_audit.tsv`）判出本文件里混了三个原版模块，
//! 其中两条 `mismatch` 的 `panic::Location` 落在 **`graphwar_event_handler.rs`**
//! （`0x3d3630` `process_events` / `0x3d38f0` `subscribe_to_event`）⇒ 那一半已按
//! `AGENTS.md` §4「文件名就是证据」搬进 **`src/graphwar_event_handler.rs`**：
//!
//! * `DISPATCH_NAME_TAGS`（72 条 名字→判别值）、`NAMED_VARIANT_COUNT`、`Event::from_dispatch_name`
//!   —— 下面用 `pub use` / 同 crate 的 `impl` 块保**老路径不变**（调用方零改动）。
//!
//! 本文件现在装的是 **`graphwar_event.rs` 的主体**：`enum Event`（74 变体）、`ALL_VARIANTS`、
//! `VARIANT_COUNT`、`Event::wire_tag`。还剩一处**有证据但不在本任务范围**的混装：
//! `GameInfo` / `GAME_INFO_FIELD_COUNT` 原版属 `graphwar_game_info.rs`
//! （serde impl 全路径 `graphwarrust::graphwar_game_info::…`，`docs/16` §30.9），
//! 现已由 `src/graphwar_game_info.rs` `pub use` 再导出；就地留下见 `docs/02` §17.4。

// ---- graphwar_event_handler.rs 的再导出（保老路径，调用方零改动）----
//
// 判据：`0x3d38f0` = `GraphwarEventHandler::subscribe_to_event`，`panic::Location` 落在
// `src/graphwar_event_handler.rs`（`fixtures/boundary_audit.tsv`），所以那张表与查表端
// 已搬到同名文件；下面两条 `pub use` 让 `crate::events::DISPATCH_NAME_TAGS` /
// `crate::events::NAMED_VARIANT_COUNT` 这两条老路径继续有效。
pub use crate::graphwar_event_handler::{DISPATCH_NAME_TAGS, NAMED_VARIANT_COUNT};

/// 联机事件枚举。
///
/// 判别值 = `0x3d38f0` 里 `mov $N,%ebx` 的立即数（`docs/114` §3 全表）。
/// **现在连续了**：74 个变体覆盖 `0..=73`（63/65 已于 2026-11-07 定死，见模块文档）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u16)]
pub enum Event {
    /// `tick_event`
    TickEvent = 0,
    /// `tick_request_event`
    TickRequest = 1,
    /// `tick_reply_event`
    TickReply = 2,
    /// `subscribe_event`
    Subscribe = 3,
    /// `new_connection_request_event`
    NewConnectionRequest = 4,
    /// `new_connection_event`
    NewConnection = 5,
    /// `connection_removed_event`
    ConnectionRemoved = 6,
    /// `connected_to_server_event`
    ConnectedToServer = 7,
    /// `new_player_request_event`
    NewPlayerRequest = 8,
    /// `new_bot_request_event`
    NewBotRequest = 9,
    /// `bot_added_event`
    BotAdded = 10,
    /// `change_team_request_event`
    ChangeTeamRequest = 11,
    /// `remove_player_request_event`
    RemovePlayerRequest = 12,
    /// `player_info_event`
    PlayerInfo = 13,
    /// `entity_removed_event`
    EntityRemoved = 14,
    /// `soldier_info_event`
    SoldierInfo = 15,
    /// `add_soldier_request_event`
    AddSoldierRequest = 16,
    /// `remove_soldier_request_event`
    RemoveSoldierRequest = 17,
    /// `axis_mode_change_request_event`
    AxisModeChangeRequest = 18,
    /// `function_mode_change_request_event`（len = 34，唯一走 `memcmp` 的一条）
    FunctionModeChangeRequest = 19,
    /// `turn_mode_change_request_event`
    TurnModeChangeRequest = 20,
    /// `time_mode_change_request_event`
    TimeModeChangeRequest = 21,
    /// `game_name_request_event`
    GameNameRequest = 22,
    /// `target_info_event`
    TargetInfo = 23,
    /// `team_info_event`
    TeamInfo = 24,
    /// `remove_team_event`
    RemoveTeam = 25,
    /// `pos_info_event`
    PosInfo = 26,
    /// `life_info_event`
    LifeInfo = 27,
    /// `life_queued_death_event`
    LifeQueuedDeath = 28,
    /// `game_name_info_event`
    GameNameInfo = 29,
    /// `game_state_info_event`
    GameStateInfo = 30,
    /// `game_start_request_event`
    GameStartRequest = 31,
    /// `function_fire_request_event`
    FunctionFireRequest = 32,
    /// `function_fire_event`
    FunctionFire = 33,
    /// `function_update_request_event`
    FunctionUpdateRequest = 34,
    /// `function_info_event`
    FunctionInfo = 35,
    /// `function_active_event`
    FunctionActive = 36,
    /// `function_points_event`
    FunctionPoints = 37,
    /// `functions_calculated_event`
    FunctionsCalculated = 38,
    /// `clear_obstacles_event`
    ClearObstacles = 39,
    /// `add_obstacle_event`
    AddObstacle = 40,
    /// `destroy_obstacle_event`
    DestroyObstacle = 41,
    /// `queue_destroy_obstacle_event`
    QueueDestroyObstacle = 42,
    /// `turn_info_event`
    TurnInfo = 43,
    /// `effect_info_event`
    EffectInfo = 44,
    /// `axis_mode_info_event`
    AxisModeInfo = 45,
    /// `function_mode_info_event`
    FunctionModeInfo = 46,
    /// `turn_mode_info_event`
    TurnModeInfo = 47,
    /// `time_mode_info_event`
    TimeModeInfo = 48,
    /// `end_of_turn_info_event`
    EndOfTurnInfo = 49,
    /// `skin_graphics_request_event`
    SkinGraphicsRequest = 50,
    /// `skin_graphics_info_event`
    SkinGraphicsInfo = 51,
    /// `face_graphics_request_event`
    FaceGraphicsRequest = 52,
    /// `face_graphics_info_event`
    FaceGraphicsInfo = 53,
    /// `hat_graphics_request_event`
    HatGraphicsRequest = 54,
    /// `hat_graphics_info_event`
    HatGraphicsInfo = 55,
    /// `entity_effect_info_event`
    EntityEffectInfo = 56,
    /// `turn_limit_info_event`
    TurnLimitInfo = 57,
    /// `turn_count_info_event`
    TurnCountInfo = 58,
    /// `name_request_event`
    NameRequest = 59,
    /// `name_info_event`
    NameInfo = 60,
    /// `color_info_event`
    ColorInfo = 61,
    /// `game_info_event`
    GameInfo = 62,
    /// 心跳/保活。**判别值 63 已在 2026-11-07 定死**（`docs/07` §5.1）：
    /// x86 侧 `.data.rel.ro 0x961608` 的 serde `VARIANTS` 表 `[63]`、
    /// 与 arm64 侧 `GraphwarEvent::serialize`(`0x4695ac`) 的跳转表(`0x19e770`) `[63]` 臂
    /// （写 len 13 的 `"GameHeartbeat"`）两条独立机制互校 72/72。
    GameHeartbeat = 63,
    /// `game_removed_event`
    GameRemoved = 64,
    /// 版本握手。**判别值 65 同法定死**（两张表 `[65]` 一致，arm64 臂写 len 11 的 `"VersionInfo"`）。
    VersionInfo = 65,
    /// `rank_request_event`
    RankRequest = 66,
    /// `rank_info_event`
    RankInfo = 67,
    /// `lock_request_event`
    LockRequest = 68,
    /// `lock_info_event`
    LockInfo = 69,
    /// `chat_message_request_event`
    ChatMessageRequest = 70,
    /// `chat_message_event`
    ChatMessage = 71,
    /// `ban_connection_request_event`
    BanConnectionRequest = 72,
    /// `clear_bans_request_event`
    ClearBansRequest = 73,
}

/// `enum Event` 的**全部 74 个变体**，按判别值升序（2026-11-07 定死，`docs/07` §5.1）。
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

impl Event {
    /// 判别值（`0x3d38f0` 里 `mov $N,%ebx` 的立即数）。
    ///
    /// **不要**把它写到线上去：线上是外部标签 JSON，没有数值判别值（`docs/96` §4）。
    pub const fn wire_tag(self) -> u16 {
        self as u16
    }
}

/// `enum Event` 的**变体总数** = 74（判别值 `0..=73` 连续无缺号，2026-11-07 定死）。
pub const VARIANT_COUNT: usize = 74;

/// `GameInfo` 结构体（`docs/07` §3.1，**9 个字段** —— `struct GameInfo with 9 elements`）。
///
/// **字段名与顺序：`逐位`**（`tools/wire_fields.py --struct 0x5060d0`：`GameInfo::serialize`
/// 的 `lea rsi / mov edx,LEN / call <serialize_field 单态>` 序列）。
///
/// ⚠️ **本结构体下方这些字段类型不是从二进制读出来的**，是按名字和上下文挑的最小表示。
/// 每种类型在二进制里都有 `serialize_field` 单态作证（同单态 = 同类型），实测是：
///
/// ```text
/// 0x3cb250  room_name            0x3cc260  game_state            ← enum GameState
/// 0x3cc060  current_player_count ← 整数族（i64/u64/usize 未分）
/// 0x3cbab0  address              ← 与 room_name **不是同一个串类型**（两个单态）
/// 0x3cb560  axis_mode            ← enum AxisMode
/// 0x3cb670  function_mode        ← enum FunctionMode
/// 0x3cbf70  turn_mode            ← enum TurnMode
/// 0x3cbce0  time_mode            ← enum TimeMode
/// 0x3cbb80  locked               ← bool
/// ```
///
/// ⇒ 原版这 9 个字段里有 **5 个是枚举**、1 个是整数、2 个是**不同**的串类型。
///
/// **T56（`docs/06-verification.md` (6-109)）取证结论**：`current_player_count` 确证是 **`u32`**（4 字节 + itoa 的
/// 无符号路径）；5 个枚举字段的真类型就是我方**已复原且逐位复核过**的那 5 个枚举
/// （`turnstate::GameState` / `graphwar_mode_manager::{AxisMode,FunctionMode,TimeMode}` /
/// `graphwar_turn_manager::TurnMode`，变体名与判别值**逐项** match）。
///
/// **T66（`docs/06-verification.md` (6-111)）已把 5 个枚举字段落成真类型**（此前是 `u8`）：拦路石是 `tests/` 里
/// **14 个**文件用 `#[path = "../src/events.rs"] mod events;` 直接包含本文件 —— 本文件一旦出现
/// `crate::turnstate::…` 就 `E0433: cannot find turnstate in the crate root`。本轮先把那批测试
/// （连同 4 个 `#[path]` 包含 `_scaffold/protocol.rs` 的）换成**真 crate 引用**
/// （`use gw2_rebuild::events;`，**断言行一条没动**，T52 先例），再改字段类型。
///
/// **仍登记（只登记不改）**：
/// * `address` 原版是 **32 字节、1 字节 tag、2 变体**的枚举：形状 = 观测（`0x3cbab0` 单态 →
///   尾调用 `0x3e73a0`，首指令 `cmp byte ptr [rdi], 0`；V4 分支 `add rdi,4`）；身份
///   （`std::net::SocketAddr`）= **推断**，拿不到符号 ⇒ **继续用 `String`**。
/// * 本结构体在**原版**的归属模块：serde impl 的完整路径是
///   `graphwarrust::graphwar_game_info::…`（`docs/16` §30.9）⇒ 正确位置是
///   [`crate::graphwar_game_info`]；本 crate 把结构体留在这里（历史原因），由
///   `graphwar_game_info.rs` 再导出，`docs/02` §17.4 已登记。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GameInfo {
    /// `String`（24 字节，值偏移 `0x00`；单态 `0x3cb250`）。
    pub room_name: String,
    /// `enum GameState`（8 变体；单态 `0x3cc260`，表现 `0x46f020`、跳表 `0x1c17c0`）。
    /// 值偏移 `0x41`。
    pub game_state: crate::turnstate::GameState,
    /// **`u32`**（4 字节：由 `GameInfo` 内存布局的偏移差定；且 `0x3cc060` 单态体里是
    /// itoa 的 u32 阈值 `0x2710`/`0x5f5e0ff` 且**无**符号检查 ⇒ 无符号 32 位）。值偏移 `0x38`。
    pub current_player_count: u32,
    /// socket 地址（`"[::1]:35245"`）。原版是 **32 字节、1 字节 tag、2 变体**的枚举
    /// （`0x3cbab0` 单态 → 尾调用 `0x3e73a0`，首指令 `cmp byte ptr [rdi], 0`）。
    /// 形状是 `std::net::SocketAddr`，但**拿不到符号** ⇒ 身份=推断，本轮仍用 `String`（登记）。
    /// 值偏移 `0x18`、占 `0x18..0x38` = 32 字节。
    pub address: String,
    /// `enum AxisMode`（4 变体；单态 `0x3cb560`、跳表 `0x1be124`）。值偏移 `0x3f`。
    pub axis_mode: crate::graphwar_mode_manager::AxisMode,
    /// `enum FunctionMode`（2 变体；单态 `0x3cb670`）。值偏移 `0x3c`。
    pub function_mode: crate::graphwar_mode_manager::FunctionMode,
    /// `enum TurnMode`（2 变体；单态 `0x3cbf70`）。值偏移 `0x3d`。
    pub turn_mode: crate::graphwar_turn_manager::TurnMode,
    /// `enum TimeMode`（6 变体；单态 `0x3cbce0`、表现 `0x518a10`、跳表 `0x1c6350`）。值偏移 `0x40`。
    pub time_mode: crate::graphwar_mode_manager::TimeMode,
    /// `bool`（值偏移 `0x3e`；单态 `0x3cbb80`）。
    pub locked: bool,
}

/// 手写 `Default`（**不**给 5 个枚举加 `Default` 依赖：原版这些枚举的 `Default` 无证据，
/// 不去猜）。9 个字段全给"空/零/首变体"，只为「能默认构造」这一条用途
/// （`tests/events.rs::game_info_field_count_is_pinned` 钉的就是这个）。
impl Default for GameInfo {
    fn default() -> Self {
        Self {
            room_name: String::new(),
            game_state: crate::turnstate::GameState::Connecting,
            current_player_count: 0,
            address: String::new(),
            axis_mode: crate::graphwar_mode_manager::AxisMode::NoAxis,
            function_mode: crate::graphwar_mode_manager::FunctionMode::NormalFunction,
            turn_mode: crate::graphwar_turn_manager::TurnMode::SequentialTurns,
            time_mode: crate::graphwar_mode_manager::TimeMode::Timer30s,
            locked: false,
        }
    }
}

/// 观测到的字段个数，供测试钉住，防止"顺手加一个字段"。
pub const GAME_INFO_FIELD_COUNT: usize = 9;

