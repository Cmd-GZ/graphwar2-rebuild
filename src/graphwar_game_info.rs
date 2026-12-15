//! 原版 `src/graphwar_game_info.rs` —— **局域网房间信标的载荷**（`GameInfo` 结构体）。
//!
//! ## 归属更正（2026-11-07，`docs/16-client.md` §30.9）
//!
//! `GameInfo` **不在** `graphwar_event.rs` 里。它的 serde impl 的完整路径是
//! `graphwarrust::graphwar_game_info::_::<impl serde::ser::Serialize for
//!  graphwarrust::graphwar_game_info::GameInfo>` —— 模块段是 `graphwar_game_info`。
//! 客户端、服务器、LAN 和 broker 共用这个九字段类型。
//! `crate::events` 只转出旧路径。Linux `0x5041b0` 解码标签 62 时
//! 直接把这 72 字节放在事件的起始位置。
//!
//! ## 它为什么在"0 个可归属函数"这一档里
//!
//! 本模块**没有任何自己的函数**：两个 impl 都生成在 `_::` 这个匿名模块下，
//! 且 `Serialize` 是泛型单态化、`Visitor` 是 serde derive 的样板
//! （`docs/02-module-map.md` §18.1 的 `expecting` 归类）。
//! **0 个可归属 ≠ 没内容**：结构体本身、它的 9 个字段、它的两条进出口全在这里。
//!
//! ## 两条进出口（`观测`，arm64 `bl` 图的**被调用方**方向）
//!
//! | 方向 | 谁在动它 |
//! |---|---|
//! | 序列化 `GameInfo::serialize`（arm64 `0x46b210`，1264 字节） | `GraphwarLanBroadcasterV6::process`（UDP 广播房间信息） |
//! | 反序列化 `__FieldVisitor::visit_str`（arm64 `0x46cd9c`，588 字节） | `serde_json` 的 `deserialize_struct`（收广播的一侧） |
//!
//! `serialize` 的 `bl` 表里 `serde_json::ser::format_escaped_str` ×10、
//! `SerializeStruct::serialize_field` ×4、`serialize_entry` ×1 ——
//! 10 次转义 + 4 次字段 + 1 次 map entry，与"9 个字段里有一组是嵌套结构"吻合
//! （`docs/07` §3.4）。**具体哪 4 个走 `serialize_field`、哪几个走 map**
//! 本轮未逐条对齐，标 `未知`。
//!
//! ## 报文形态
//!
//! LAN 发现是 **JSON**（`serde_json`，不是二进制协议）——
//! 这与 `docs/09-network.md` 里"局域网用 `GameInfo` 广播"一致，
//! 也解释了为什么这个结构体可以同时被 `GraphwarLanBroadcasterV6` 与
//! `GraphwarLanVBox`（`update_game_list`）两边用：
//!
//! ```text
//! graphwarrust::core::ptr::drop_in_place<
//!     core::result::Result<graphwar_game_info::GameInfo, serde_json::error::Error>>
//! ```
//!
//! 那个 `drop_in_place` 符号本身就是"`GameInfo` 从 `serde_json` 里出/入"的硬证据。

/// 字段顺序见 `0x5060d0` 的序列化调用。九个偏移由
/// `tools/event_layout_oracle.py` 在原版的 GameInfo 事件上分别测量。
/// `SocketAddr` 的源类型名根据值布局与编解码行为推断。
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct GameInfo {
    /// `String`（24 字节，值偏移 `0x00`；单态 `0x3cb250`）。
    pub room_name: String,
    /// `enum GraphwarGameState`（8 变体；单态 `0x3cc260`，表现 `0x46f020`、跳表 `0x1c17c0`）。
    /// 值偏移 `0x41`。
    pub game_state: crate::graphwar_game_state_manager::GraphwarGameState,
    /// **`u32`**（4 字节：由 `GameInfo` 内存布局的偏移差定；且 `0x3cc060` 单态体里是
    /// itoa 的 u32 阈值 `0x2710`/`0x5f5e0ff` 且**无**符号检查 ⇒ 无符号 32 位）。值偏移 `0x38`。
    pub current_player_count: u32,
    /// Linux `0x3cbab0`，IPv4/IPv6 均占 32 字节，偏移 `0x18`。
    pub address: std::net::SocketAddr,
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
/// 宿主占位值。服务端发布时填入 `[::1]` 与实际端口。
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

/// 观测到的字段个数，供测试钉住，防止"顺手加一个字段"。
pub const GAME_INFO_FIELD_COUNT: usize = 9;

/// 字段名（serde 键），按 `docs/07` §3.4 的顺序。
///
/// `逐位`：`visit_str` 里逐个字符串比较（同一套手法见 `docs/07` §5.2 的枚举）。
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

/// LAN 广播里这个结构体的 serde 名字（`serialize_newtype_variant` 的第二个参数）。
///
/// `观测`：`GameInfo::serialize` 的调用者之一是
/// `<&mut serde_json::ser::Serializer as Serializer>::serialize_newtype_variant`
/// ⇒ `GameInfo` 在这条链上是**新类型变体的载荷**，包它的外层枚举是
/// `graphwar_event::GameInfoEvent`（判别值 62，`docs/07` §5.1）。
pub const SERDE_NEWTYPE_HOST: &str = "GameInfoEvent";

/// LAN 广播的判别值（`docs/07` §5.1 的 VARIANTS 表第 62 格，`逐位`）。
pub const GAME_INFO_EVENT_TAG: u16 = 62;
