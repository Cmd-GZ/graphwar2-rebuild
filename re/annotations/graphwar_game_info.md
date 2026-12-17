# Reverse-Engineering Annotations: `src/graphwar_game_info.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_game_info.rs`)
- **Current location**: `src/graphwar_game_info.rs`
- **Migrated comment lines**: 73 full-line comments (31 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L44`

```rust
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
```

## Item & Inline Reverse-Engineering Comments

### `L46–L48` — struct GameInfo

```rust
/// 字段顺序见 `0x5060d0` 的序列化调用。九个偏移由
/// `tools/event_layout_oracle.py` 在原版的 GameInfo 事件上分别测量。
/// `SocketAddr` 的源类型名根据值布局与编解码行为推断。
```

### `L51` — `struct GameInfo`

```rust
/// `String`（24 字节，值偏移 `0x00`；单态 `0x3cb250`）。
```

### `L53–L54` — `struct GameInfo`

```rust
/// `enum GraphwarGameState`（8 变体；单态 `0x3cc260`，表现 `0x46f020`、跳表 `0x1c17c0`）。
/// 值偏移 `0x41`。
```

### `L56–L57` — `struct GameInfo`

```rust
/// **`u32`**（4 字节：由 `GameInfo` 内存布局的偏移差定；且 `0x3cc060` 单态体里是
/// itoa 的 u32 阈值 `0x2710`/`0x5f5e0ff` 且**无**符号检查 ⇒ 无符号 32 位）。值偏移 `0x38`。
```

### `L59` — `struct GameInfo`

```rust
/// Linux `0x3cbab0`，IPv4/IPv6 均占 32 字节，偏移 `0x18`。
```

### `L61` — `struct GameInfo`

```rust
/// `enum AxisMode`（4 变体；单态 `0x3cb560`、跳表 `0x1be124`）。值偏移 `0x3f`。
```

### `L63` — `struct GameInfo`

```rust
/// `enum FunctionMode`（2 变体；单态 `0x3cb670`）。值偏移 `0x3c`。
```

### `L65` — `struct GameInfo`

```rust
/// `enum TurnMode`（2 变体；单态 `0x3cbf70`）。值偏移 `0x3d`。
```

### `L67` — `struct GameInfo`

```rust
/// `enum TimeMode`（6 变体；单态 `0x3cbce0`、表现 `0x518a10`、跳表 `0x1c6350`）。值偏移 `0x40`。
```

### `L69` — `struct GameInfo`

```rust
/// `bool`（值偏移 `0x3e`；单态 `0x3cbb80`）。
```

### `L73–L76` — impl Default for GameInfo

```rust
/// 手写 `Default`（**不**给 5 个枚举加 `Default` 依赖：原版这些枚举的 `Default` 无证据，
/// 不去猜）。9 个字段全给"空/零/首变体"，只为「能默认构造」这一条用途
/// （`tests/events.rs::game_info_field_count_is_pinned` 钉的就是这个）。
/// 宿主占位值。服务端发布时填入 `[::1]` 与实际端口。
```

### `L93` — const GAME_INFO_FIELD_COUNT: usize = 9

```rust
/// 观测到的字段个数，供测试钉住，防止"顺手加一个字段"。
```

### `L96–L98` — const GAME_INFO_FIELDS: [&str; GAME_INFO_FIELD_COUNT] = [

```rust
/// 字段名（serde 键），按 `docs/07` §3.4 的顺序。
///
/// `逐位`：`visit_str` 里逐个字符串比较（同一套手法见 `docs/07` §5.2 的枚举）。
```

### `L111–L116` — const SERDE_NEWTYPE_HOST: &str = "GameInfoEvent"

```rust
/// LAN 广播里这个结构体的 serde 名字（`serialize_newtype_variant` 的第二个参数）。
///
/// `观测`：`GameInfo::serialize` 的调用者之一是
/// `<&mut serde_json::ser::Serializer as Serializer>::serialize_newtype_variant`
/// ⇒ `GameInfo` 在这条链上是**新类型变体的载荷**，包它的外层枚举是
/// `graphwar_event::GameInfoEvent`（判别值 62，`docs/07` §5.1）。
```

### `L119` — const GAME_INFO_EVENT_TAG: u16 = 62

```rust
/// LAN 广播的判别值（`docs/07` §5.1 的 VARIANTS 表第 62 格，`逐位`）。
```
