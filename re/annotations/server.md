# Reverse-Engineering Annotations: `src/server.rs`

- **Baseline source**: `master @ 670cee9f` (`src/server.rs`)
- **Current location**: `re/scaffold/server.rs (legacy scaffold moved out of src/)`
- **Migrated comment lines**: 7 full-line comments (2 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L2`

```rust
//! 离线示例的握手与时钟入口。实际连接交给 `GraphwarServerConnectionHandler`。
//! 固定七条报文来自一次空房间抓包，原版订阅者顺序会随散列种子变化。
```

## Item & Inline Reverse-Engineering Comments

### `L6–L8` — fn on_tick_request(base_tick: i64, base_ms: i64, now_ms: i64) -> String

```rust
/// 对 `TickRequest` 的应答。
///
/// 实测：`current_tick = base_tick + round(经过毫秒 * 60 / 1000)`（见 `crate::graphwar_tick_handler`）。
```

### `L20` — `mod tick_tests > fn tick_reply_matches_captured_format()`

```rust
// 抓包里的样本形如 {"TickReply":{"current_tick":5}}
```

### `L33` — `mod tick_tests > fn tick_reply_matches_captured_format()`

```rust
// 用基准值构造同样的 tick，输出必须与抓包逐字节相同
```
