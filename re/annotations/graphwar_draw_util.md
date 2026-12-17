# Reverse-Engineering Annotations: `src/graphwar_draw_util.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_draw_util.rs`)
- **Current location**: `src/graphwar_draw_util.rs`
- **Migrated comment lines**: 10 full-line comments (7 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L7`

```rust
//! GraphwarDrawUtil 的唯一导出方法（Android 2.0.60 `0x4c3b38`）。
//!
//! 〔观测〕Linux `0x4be6e0` 读取可空客户端的 +0x40 容器。四次查找分别是
//! 本地玩家、电脑玩家、队伍、回合。`0x4beb95..0x4bebb6` 将四个布尔值
//! 按低到高字节装进 eax，供棋盘、实体、特效和结算弹窗读取。
//! 〔逐位〕受控玩家与回合输入见 `tools/draw_util_oracle.py`。
//! 〔推断〕原始类型的字段拼写及工具类型是否为空结构体。
```

## Item & Inline Reverse-Engineering Comments

### `L16` — struct TeamOverview

```rust
/// 位 0、8、16、24 均只统计本机且不在电脑玩家表中的玩家。
```

### `L54` — fn get_team_overview(client: Option<&GraphwarGameClient>) -> TeamOverview
- Scope: `impl GraphwarDrawUtil`

```rust
/// Linux `0x4be6e0`，空客户端在 `0x4beaf7` 返回 0。
```

### `L64` — inline: `let local = modules.get_module::<GraphwarLocalPlayerManager>().unwrap();`

```rust
// 0x46c430
```

### `L65` — inline: `let bots = modules.get_module::<ComputerPlayers>().unwrap();`

```rust
// 0x46b460
```

### `L66` — inline: `let teams = modules.get_module::<GraphwarTeamManager>().unwrap();`

```rust
// 0x46b8b0
```

### `L67` — inline: `let turns = modules.get_module::<GraphwarTurnManager>().unwrap();`

```rust
// 0x46b740
```

### `L68` — inline: `let current = turns.borrow().get_current_turn_players();`

```rust
// 0x4be7f1
```

### `L70` — inline: `let team = teams.borrow().get_team(id);`

```rust
// 0x4be997
```

### `L72` — `impl GraphwarDrawUtil > fn from_modules(modules: &GraphwarModuleContainer) -> TeamOverview`

```rust
// 0x4be904 → 0x4be950，命中电脑玩家键后跳过全部四个标志。
```
