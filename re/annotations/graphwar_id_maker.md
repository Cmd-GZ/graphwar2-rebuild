# Reverse-Engineering Annotations: `src/graphwar_id_maker.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_id_maker.rs`)
- **Current location**: `src/graphwar_id_maker.rs`
- **Migrated comment lines**: 19 full-line comments (8 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L16`

```rust
//! `graphwar_id_maker.rs` —— 全局唯一 ID 发生器 `GraphwarIdMaker`。
//!
//! 原版这个模块**没有独立的 `FUNC` 符号**：Android 2.0.60 的 `.symtab` 里只剩一个 LOCAL OBJECT
//! `graphwarrust::graphwar_id_maker::GraphwarIdMaker::get_unique_id::CURRENT_ID`
//! （`.data` arm64 `0x8b4378`，4 字节），`get_unique_id` 本体被内联进调用方。
//!
//! # 证据
//!
//! | 事实 | 来源 | 档位 |
//! |---|---|---|
//! | 计数器是 4 字节全局，初值 `1` | arm64 `.data` 初值；Linux x86-64 `.so` 里 `mov ebx,1` + `lock xadd [rip+…],ebx`，计数器槽 `0x9c10c0` | **逐位** |
//! | 取值方式 = 先返回旧值、再 `+1`（`fetch_add(1)`，`lock xadd`） | Linux `0x474b55` 起的那条 `lock xadd` | **逐位** |
//! | 内存序 | Android 十处均为 `ldxr/add/stxr/cbnz`，见 `tools/id_maker_oracle.py` | 指令**观测**，源表达式 `Ordering::Relaxed` 为**推断** |
//!
//! Linux 十处 `lock xadd` 读取同一静态地址，见 `docs/06-verification.md` §22。
//! 进程内的事件订阅、后端订阅、连接、玩家、士兵、靶子、开局同步和特效共用编号。
```

## Item & Inline Reverse-Engineering Comments

### `L20` — struct GraphwarIdMaker

```rust
/// 原版 `GraphwarIdMaker`（零大小类型，状态全在函数内静态 `CURRENT_ID` 里）。
```

### `L24` — fn get_unique_id() -> u32
- Scope: `impl GraphwarIdMaker`

```rust
/// 取下一个唯一 ID：进程首次取号返回 `1`，之后按 u32 回绕，包含零。
```

### `L38` — `mod tests > fn nearby_ids_increase_without_resetting_the_process_counter()`

```rust
// 计数器是进程全局的，别的测试线程也可能取号，所以只断言：不为 0、且单线程内严格递增。
```
