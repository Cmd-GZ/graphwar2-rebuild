# Reverse-Engineering Annotations: `src/graphwar_event_queue.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_event_queue.rs`)
- **Current location**: `src/graphwar_event_queue.rs`
- **Migrated comment lines**: 64 full-line comments (22 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L49`

```rust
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
//!   它不改缓冲开关，不操作网络。见 `tools/event_queue_oracle.py` 与 `tools/function_manager_oracle.py`。
//! * 构造关卡 `0x4671e1` 经 GOT `0x9baee0` 调用此函数；arm64 `send_buffer`
//!   `0x3d793c` 的直接调用也来自 `generate_level_custom +0x424`。
//!
//! ## 函数清单（arm64 符号，`观测`）
//!
//! Android 的独立符号有 `add_event`、`send_buffer`。该表中未见 `new`、`tick`、
//! 没有 `subscribe_to_events_event_handler` —— 与"manager"的形态（`new` +
//! `subscribe_to_events_event_handler` + `send_all_info_events`）**完全不同**，
//! 这是它不在注册表里的结构性原因。
```

## Item & Inline Reverse-Engineering Comments

### `L56–L60` — struct GraphwarEventQueue

```rust
/// 出站事件缓冲。
///
/// 原版 `GraphwarEventQueue`（Windows 符号 `add_event` / `get_event` / `send_buffer` /
/// `clear_buffer`）内部由主队列 `VecDeque<GraphwarEvent>`、暂存缓冲 `Vec<GraphwarEvent>` 与
/// `buffering: bool` 组成。探针可用 [`Self::drain_tags`] 读取主队列的判别值。
```

### `L78` — fn add_event(&mut self, event: GraphwarEvent)
- Scope: `impl GraphwarEventQueue`

```rust
/// Linux 0x3d3530。两条分支都移动同一个 72 字节的事件。
```

### `L87` — fn set_buffering(&mut self, buffering: bool)
- Scope: `impl GraphwarEventQueue`

```rust
/// 切换是否暂存到 `staged` 缓冲（对应原版 `buffering` 标志位）。
```

### `L96` — fn send_buffer(&mut self)
- Scope: `impl GraphwarEventQueue`

```rust
/// Linux 0x3d3410。按暂存顺序克隆到主队尾，然后释放暂存事件，保留容量与开关。
```

### `L104` — fn clear_buffer(&mut self)
- Scope: `impl GraphwarEventQueue`

```rust
/// 清空暂存缓冲（对应原版 `GraphwarEventQueue::clear_buffer`）。
```

### `L109` — fn staged_len(&self) -> usize
- Scope: `impl GraphwarEventQueue`

```rust
/// 暂存缓冲当前条数。
```

### `L114` — fn get_event(&mut self) -> Option<GraphwarEvent>
- Scope: `impl GraphwarEventQueue`

```rust
/// Windows 具名 get_event，Linux 0x3d3630 的处理循环只取主队首。
```

### `L119` — fn drain_entries(&mut self) -> Vec<GraphwarEvent>
- Scope: `impl GraphwarEventQueue`

```rust
/// 整批取走所有条目（保留完整载荷与 FIFO 顺序）。
```

### `L124` — fn drain_tags(&mut self) -> Vec<Event>
- Scope: `impl GraphwarEventQueue`

```rust
/// 离线观测只在出队后投影为判别值。
```

### `L129` — fn clear(&mut self)
- Scope: `impl GraphwarEventQueue`

```rust
/// 清空主队列与暂存缓冲。
```

### `L135` — fn len(&self) -> usize
- Scope: `impl GraphwarEventQueue`

```rust
/// 主队列中的事件总数。
```
