# Reverse-Engineering Annotations: `src/graphwar_replay_reader.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_replay_reader.rs`)
- **Current location**: `src/graphwar_replay_reader.rs`
- **Migrated comment lines**: 37 full-line comments (15 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L16`

```rust
//! 回放读取器从 `user://replays/` 更新文件名列表，把单个文件解成 Vec<EventInfo>。
//! 播放器另行处理时钟和派发。这里保留原文件顺序。
//!
//! | 原版函数 | Android arm64 | Linux x86-64 | 观测 |
//! |---|---|---|---|
//! | load_games | `0x3da190` | `0x3d76f0` | `0x3d7813` 复制 8 字节 GString，`0x3bf8a0` 转成 24 字节 String，`0x3d78ce` 覆盖旧 Vec |
//! | load_game | `0x3da370` | `0x3d7950` | `0x3d7a3d` 用 READ 打开，`0x3d7a89` 给出 10,000,000 字节上限 |
//!
//! 〔观测〕Linux `0x3d79af` 和 `0x3d79bd` 直接物化重叠的两个八字节立即数，
//! 合出 15 字节目录名。查目录字符串引用会漏掉该处。`0x3d5740` 是写入函数。
//! `0x3d79ea` 从第三个寄存器参数取文件名指针和长度，`0x3d83ae` 读取容量并释放。
//! 〔推断〕传入名称为按值 String，列表存于 reader 自身。
//!
//! 〔逐位〕tools/replay_reader_oracle.py 运行两条入口和原版写入函数。
//! 整体解压或 UTF-8 转换失败得到空表。成功后逐行走 EventInfo 的 serde
//! visitor，局部错误只丢该行。首个 gzip 成员之后的字节不进入事件列表。
```

## Item & Inline Reverse-Engineering Comments

### `L24` — const REPLAY_DIR: &str = "user://replays/"

```rust
/// 档位：**逐位**（arm64 `.rodata 0x19bdef` + `mov w1,#0xf`；x86 `0x1bf7d7` + `mov $0xf`）。
```

### `L27` — const REPLAY_DIR_LEN: usize = 15

```rust
/// [`REPLAY_DIR`] 的字节数（指令里的立即数 `0xf`）。档位：**观测**（`0x3da1bc`）。
```

### `L30–L32` — const FILE_MODE_READ: i32 = 1

```rust
/// `FileAccess::open` 的模式实参。Godot 的 `Mode::READ` = **1**。
///
/// 档位：**观测**（arm64 `0x3da400 mov w1,#1`）；"1 就是 READ"是 Godot 枚举口径（**推断**）。
```

### `L35` — enum ReplayReadError

```rust
/// 读一个回放的失败原因。
```

### `L38` — `enum ReplayReadError`

```rust
/// 文件不存在 / 读不动。
```

### `L40` — `enum ReplayReadError`

```rust
/// gzip 解压失败。
```

### `L42` — `enum ReplayReadError`

```rust
/// 解压出来不是 UTF-8。
```

### `L44` — `enum ReplayReadError`

```rust
/// 一行都没解析出来。
```

### `L49` — fn as_str(self) -> &'static str
- Scope: `impl ReplayReadError`

```rust
/// 稳定的短名（测试与日志用）。
```

### `L60–L63` — fn replay_file(name: &str) -> String

```rust
/// 回放文件名 → Godot 路径。`REPLAY_DIR` 自带斜杠，所以**不插**分隔符。
///
/// 与 `graphwar_game_recorder::replay_path` 的 `user://replays/<unix 秒>` 同一个口径；
/// 区别是这个函数接受**任意**名字（回放界面拿到的是目录里已有的名字）。
```

### `L71` — struct GraphwarReplayReader

```rust
/// Linux 0x3d78ce..0x3d78dc replaces the previous 24-byte Vec.
```

### `L86` — fn load_game<B: AsRef<[u8]>>(
- Scope: `impl GraphwarReplayReader`

```rust
/// 0x3d7950. The host supplies FileAccess::open and get_buffer.
```

### `L115` — fn load_game(name: &str, bytes: &[u8]) -> Vec<EventInfo>

```rust
/// Standalone adapter for a captured file.
```

### `L133–L134` — fn load_game_bytes(name: &str, bytes: &[u8]) -> Result<Vec<EventInfo>, ReplayReadError>

```rust
/// Analysis and debug entry points also accept plain JSONL. The room
/// browser calls load_game, which always requires a gzip member.
```

### `L165` — fn last_tick(events: &[EventInfo]) -> Option<u32>

```rust
/// Highest tick, which can differ from the last tick in file order.
```
