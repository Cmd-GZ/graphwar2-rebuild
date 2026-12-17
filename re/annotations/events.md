# Reverse-Engineering Annotations: `src/events.rs`

- **Baseline source**: `master @ 670cee9f` (`src/events.rs`)
- **Current location**: `re/scaffold/events.rs (legacy scaffold moved out of src/)`
- **Migrated comment lines**: 160 full-line comments (31 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L53`

```rust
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
//! 复现命令为 `.reference/venv/bin/python tools/event_tags.py`。各平台动态投递见
//! `tools/event_handler_oracle.py` 与 `docs/06-verification.md` §109。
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
```

### `L55–L66`

```rust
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
//! 此处保留 `Event` 的 74 个逻辑编号与顺序。
//! `GameInfo` 定义在原版 serde 符号所属的 `graphwar_game_info`。
```

## Item & Inline Reverse-Engineering Comments

### `L68–L73`

```rust
// ---- graphwar_event_handler.rs 的再导出（保老路径，调用方零改动）----
//
// 判据：`0x3d38f0` = `GraphwarEventHandler::subscribe_to_event`，`panic::Location` 落在
// `src/graphwar_event_handler.rs`（`fixtures/boundary_audit.tsv`），所以那张表与查表端
// 已搬到同名文件；下面两条 `pub use` 让 `crate::events::DISPATCH_NAME_TAGS` /
// `crate::events::NAMED_VARIANT_COUNT` 这两条老路径继续有效。
```

### `L76–L79` — enum Event

```rust
/// 联机事件枚举。
///
/// 72 个订阅名的编号见 `0x3d38f0` 中 `mov $N,%ebx` 的立即数。另两项见模块文档。
/// **现在连续了**：74 个变体覆盖 `0..=73`（63/65 已于 2026-11-07 定死，见模块文档）。
```

### `L83` — `enum Event`

```rust
/// `tick_event`
```

### `L85` — `enum Event`

```rust
/// `tick_request_event`
```

### `L87` — `enum Event`

```rust
/// `tick_reply_event`
```

### `L89` — `enum Event`

```rust
/// `subscribe_event`
```

### `L91` — `enum Event`

```rust
/// `new_connection_request_event`
```

### `L93` — `enum Event`

```rust
/// `new_connection_event`
```

### `L95` — `enum Event`

```rust
/// `connection_removed_event`
```

### `L97` — `enum Event`

```rust
/// `connected_to_server_event`
```

### `L99` — `enum Event`

```rust
/// `new_player_request_event`
```

### `L101` — `enum Event`

```rust
/// `new_bot_request_event`
```

### `L103` — `enum Event`

```rust
/// `bot_added_event`
```

### `L105` — `enum Event`

```rust
/// `change_team_request_event`
```

### `L107` — `enum Event`

```rust
/// `remove_player_request_event`
```

### `L109` — `enum Event`

```rust
/// `player_info_event`
```

### `L111` — `enum Event`

```rust
/// `entity_removed_event`
```

### `L113` — `enum Event`

```rust
/// `soldier_info_event`
```

### `L115` — `enum Event`

```rust
/// `add_soldier_request_event`
```

### `L117` — `enum Event`

```rust
/// `remove_soldier_request_event`
```

### `L119` — `enum Event`

```rust
/// `axis_mode_change_request_event`
```

### `L121` — `enum Event`

```rust
/// `function_mode_change_request_event`（len = 34，唯一走 `memcmp` 的一条）
```

### `L123` — `enum Event`

```rust
/// `turn_mode_change_request_event`
```

### `L125` — `enum Event`

```rust
/// `time_mode_change_request_event`
```

### `L127` — `enum Event`

```rust
/// `game_name_request_event`
```

### `L129` — `enum Event`

```rust
/// `target_info_event`
```

### `L131` — `enum Event`

```rust
/// `team_info_event`
```

### `L133` — `enum Event`

```rust
/// `remove_team_event`
```

### `L135` — `enum Event`

```rust
/// `pos_info_event`
```

### `L137` — `enum Event`

```rust
/// `life_info_event`
```

### `L139` — `enum Event`

```rust
/// `life_queued_death_event`
```

### `L141` — `enum Event`

```rust
/// `game_name_info_event`
```

### `L143` — `enum Event`

```rust
/// `game_state_info_event`
```

### `L145` — `enum Event`

```rust
/// `game_start_request_event`
```

### `L147` — `enum Event`

```rust
/// `function_fire_request_event`
```

### `L149` — `enum Event`

```rust
/// `function_fire_event`
```

### `L151` — `enum Event`

```rust
/// `function_update_request_event`
```

### `L153` — `enum Event`

```rust
/// `function_info_event`
```

### `L155` — `enum Event`

```rust
/// `function_active_event`
```

### `L157` — `enum Event`

```rust
/// `function_points_event`
```

### `L159` — `enum Event`

```rust
/// `functions_calculated_event`
```

### `L161` — `enum Event`

```rust
/// `clear_obstacles_event`
```

### `L163` — `enum Event`

```rust
/// `add_obstacle_event`
```

### `L165` — `enum Event`

```rust
/// `destroy_obstacle_event`
```

### `L167` — `enum Event`

```rust
/// `queue_destroy_obstacle_event`
```

### `L169` — `enum Event`

```rust
/// `turn_info_event`
```

### `L171` — `enum Event`

```rust
/// `effect_info_event`
```

### `L173` — `enum Event`

```rust
/// `axis_mode_info_event`
```

### `L175` — `enum Event`

```rust
/// `function_mode_info_event`
```

### `L177` — `enum Event`

```rust
/// `turn_mode_info_event`
```

### `L179` — `enum Event`

```rust
/// `time_mode_info_event`
```

### `L181` — `enum Event`

```rust
/// `end_of_turn_info_event`
```

### `L183` — `enum Event`

```rust
/// `skin_graphics_request_event`
```

### `L185` — `enum Event`

```rust
/// `skin_graphics_info_event`
```

### `L187` — `enum Event`

```rust
/// `face_graphics_request_event`
```

### `L189` — `enum Event`

```rust
/// `face_graphics_info_event`
```

### `L191` — `enum Event`

```rust
/// `hat_graphics_request_event`
```

### `L193` — `enum Event`

```rust
/// `hat_graphics_info_event`
```

### `L195` — `enum Event`

```rust
/// `entity_effect_info_event`
```

### `L197` — `enum Event`

```rust
/// `turn_limit_info_event`
```

### `L199` — `enum Event`

```rust
/// `turn_count_info_event`
```

### `L201` — `enum Event`

```rust
/// `name_request_event`
```

### `L203` — `enum Event`

```rust
/// `name_info_event`
```

### `L205` — `enum Event`

```rust
/// `color_info_event`
```

### `L207` — `enum Event`

```rust
/// `game_info_event`
```

### `L209–L212` — `enum Event`

```rust
/// 心跳/保活。**判别值 63 已在 2026-11-07 定死**（`docs/07-protocol.md` §2）：
/// x86 侧 `.data.rel.ro 0x961608` 的 serde `VARIANTS` 表 `[63]`、
/// 与 arm64 侧 `GraphwarEvent::serialize`(`0x4695ac`) 的跳转表(`0x19e770`) `[63]` 臂
/// （写 len 13 的 `"GameHeartbeat"`）两条独立机制互校 72/72。
```

### `L214` — `enum Event`

```rust
/// `game_removed_event`
```

### `L216` — `enum Event`

```rust
/// 版本握手。**判别值 65 同法定死**（两张表 `[65]` 一致，arm64 臂写 len 11 的 `"VersionInfo"`）。
```

### `L218` — `enum Event`

```rust
/// `rank_request_event`
```

### `L220` — `enum Event`

```rust
/// `rank_info_event`
```

### `L222` — `enum Event`

```rust
/// `lock_request_event`
```

### `L224` — `enum Event`

```rust
/// `lock_info_event`
```

### `L226` — `enum Event`

```rust
/// `chat_message_request_event`
```

### `L228` — `enum Event`

```rust
/// `chat_message_event`
```

### `L230` — `enum Event`

```rust
/// `ban_connection_request_event`
```

### `L232` — `enum Event`

```rust
/// `clear_bans_request_event`
```

### `L236–L239` — const ALL_VARIANTS: [Event; VARIANT_COUNT] = [

```rust
/// `enum Event` 的**全部 74 个变体**，按判别值升序（2026-11-07 定死，`docs/07-protocol.md` §2）。
///
/// 用途：不经过 `DISPATCH_NAME_TAGS` 也能校验"某个判别值是否存在于枚举里"——
/// 这很重要，因为 `GameHeartbeat`(63) 与 `VersionInfo`(65) **没有** `*_event` 派发名。
```

### `L263–L265` — fn wire_tag(self) -> u16
- Scope: `impl Event`

```rust
/// 判别值（`0x3d38f0` 里 `mov $N,%ebx` 的立即数）。
///
/// **不要**把它写到线上去：线上是外部标签 JSON，没有数值判别值（`docs/07-protocol.md` §1）。
```

### `L271` — const VARIANT_COUNT: usize = 74

```rust
/// `enum Event` 的**变体总数** = 74（判别值 `0..=73` 连续无缺号，2026-11-07 定死）。
```
