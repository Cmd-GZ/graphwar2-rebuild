# Reverse-Engineering Annotations: `src/graphwar_event_handler.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_event_handler.rs`)
- **Current location**: `src/graphwar_event_handler.rs`
- **Migrated comment lines**: 103 full-line comments (46 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L68`

```rust
//! `graphwar_event_handler.rs`：**事件名 → 判别值**的分派层（原版 `GraphwarEventHandler`）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **ELF vaddr**（Ghidra/REA 的反编译地址 = 本地址 + `0x100000`）。
//!
//! # 1. 为什么这个文件存在（边界证据）
//!
//! 本模块此前**没有同名文件**，内容混在 `src/events.rs`（`enum Event` + 本文件那张表 + `GameInfo`）。
//! T24 的逐函数边界审计（[`docs/06-verification.md`](../docs/06-verification.md) (6-74)、
//! `fixtures/boundary_audit.tsv`）按 `panic::Location` 硬归属，判出两条 `mismatch`：
//!
//! | 地址 | 符号名（`fixtures/name_to_addr_v2.tsv` 三向匹配的真名） | `panic::Location` 主文件 | 锚点（原版行号） |
//! |---|---|---|---|
//! | `0x3d3630` | `GraphwarEventHandler::process_events` | `src/graphwar_event_handler.rs` | 1（`:467`） |
//! | `0x3d38f0` | `GraphwarEventHandler::subscribe_to_event` | 同上 | 3（`:396 :407 :454`） |
//!
//! 单模块、一边倒 ⇒ `AGENTS.md` §1.4「**文件名就是证据**」：原版有这个模块，我们就要有这个同名
//! `.rs`。本文件即按该证据从 `src/events.rs` 切出来的落点（T30 / `task-27`，2026-11-26）。
//!
//! # 2. 原版入口
//!
//! `new` 接管队列，`subscribe_to_event` 注册回调，`process_events` 投递到主队列为空。
//! 逻辑编号和订阅名查询只供观察。`process_observed` 在 `_scaffold/protocol.rs` 里。
//!
//! # 2b. `GraphwarEventHandler` 的订阅表（T49 搬回来的那部分）
//!
//! ⚠️ **T49 之前**：本文件只有"名字 → 判别值"那张表，订阅表与投递泵写在
//! `src/_scaffold/root_wiring.rs` 的 `KernelBus` 里（`KernelBus::subscribe` /
//! `KernelBus::pump`）—— 违反 `AGENTS.md` §1.4「文件名就是证据」（原版这两条函数的
//! `panic::Location` 主文件就是**本文件**）。T36 审计（`docs/06-verification.md` (6-86.4)）把这列为第 ③ 处。
//!
//! **观测**（Linux）。`0x3d3641` 从对象首字取队列 Rc。`0x3d3770..0x3d37e5`
//! 每次弹出一个 72 B 事件并释放 RefCell 写借用，再在 `0x3d3821..0x3d3841` 取枚举判别值。
//! 外表在 +0x08，散列器在 +0x28，桶宽 56 B（`0x3d36a6`）。内表桶宽 24 B，
//! `0x3d3710..0x3d372d` 按占用位遍历、调用虚表 +0x20。Windows 2.0.60 DLL
//! `0x1800813d0` 的析构符号含 `Box<dyn FnMut(&GraphwarEvent)>`。
//! `0x3d4e15` 用全局 `0x9c10c0`（初值 1）的 32 位原子自增旧值作订阅编号。
//!
//! 〔观测〕Windows `new`（RVA 0x136090）接管队列 Rc，建立空表。未知名字走
//! Linux 0x3d469a 的显式 panic（454:17）。各平台二进制复核见
//! `tools/event_handler_oracle.py` 与 `docs/06-verification.md` §109。
//! 〔推断〕外键用 `Discriminant<GraphwarEvent>` 表达。0x3d38f0 依名字构造样本，
//! 其中两条解析 `127.0.0.1:8080`。取判别值后，带析构的样本走 0x3e6830。
//! 被优化掉的标量初值、原始类型别名和原子操作的 Ordering 未知。回调按桶序运行。
//!
//! # 3. 判别值从哪来（`0x3d38f0` 的两道自校验）
//!
//! `0x3d38f0` 先按 `len(name) - 10` 查 25 项跳表 `0x1be9c8`，再在每条长度分支里做逐字节相等
//! 比较（两条 `pcmpeqb`；短名字走 `movabs` + `xor` 的整数比较；len = 34 走 `memcmp`），
//! 命中后把判别值 `mov $N,%ebx`。72 条名字全部解出，两道自校验都过：
//!
//! 1. 每个相等测试的字节区间并集**恰好铺满** `[0, len)`（72/72，无空洞无冲突）；
//! 2. 在 17 条显式写高位标签的分支中，`+0` 的 tag word
//!    `0x8000000000000000 | N` 与 `%ebx` **完全相等**（17/17）。另有 GameInfo 样本首字是空字符串容量。
//!
//! 复现命令为 `.reference/venv/bin/python tools/event_tags.py`，见 `docs/07-protocol.md`。
//!
//! # 4. 判别值不上线（这条仍然成立）
//!
//! 线上走的是 serde 的**外部标签 JSON**（`{"NameInfo":{…}}`），事件被写成 `{变体名: 字段}`。
//! 线上和回放只写变体名与字段，见 `docs/07-protocol.md` §1–2。
//! ⇒ 判别值是**内部保真**（`0x3d38f0` 的分派键），改它**不会**改变任何线格式。
//!
//! # 5. 公开路径
//!
//! `src/events.rs` 仍在 `pub use` 这两个名字，所以 `crate::events::DISPATCH_NAME_TAGS` /
//! `crate::events::NAMED_VARIANT_COUNT` / `Event::from_dispatch_name` 三条老路径**一个字都没变**
//! （调用方零改动，见 `fixtures/boundary_split_plan.txt` §2）。
```

## Item & Inline Reverse-Engineering Comments

### `L84–L86`

```rust
// Linux 0x3d38f0 uses a name-specific prototype to obtain a discriminant.
// Optimized-out scalar fields are placeholders. They never reach the queue.
// Keep the introspection table and the typed dispatch path in one declaration.
```

### `L89` — const DISPATCH_NAME_TAGS: &[(&str, Event)] = &[

```rust
/// The 72 names accepted by subscribe_to_event, ordered by internal discriminant.
```

### `L323–L327` — const NAMED_VARIANT_COUNT: usize = 72

```rust
/// 具名变体的个数（实测口径：`0x3d38f0` 解出 72 条）。
/// **有派发名字**（`*_event`，即 `0x3d38f0` 那张表里出现过的）的变体数 = 72。
///
/// ⚠️ 与 [`crate::events::VARIANT_COUNT`] 不同：`GameHeartbeat`(63) 与 `VersionInfo`(65) **没有**
/// `*_event` 名字、也不进名字分派表。队列能容纳全部 74 种，具名派发的只有 72 种。
```

### `L330–L335` — impl Event

```rust
/// `Event` 的**派发名查表端** —— `0x3d38f0` 里那一长串「比名字、命中就 `mov $N,%ebx`」的重建。
///
/// 为什么这个 `impl` 块在本文件而不在 `src/events.rs`：它的唯一证据就是 `0x3d38f0`
/// （`GraphwarEventHandler::subscribe_to_event`）那条函数，`panic::Location` 落在
/// `src/graphwar_event_handler.rs`（见模块文档 §1）。Rust 允许同 crate 的 `impl` 块分居两文件，
/// 所以类型留在 `events.rs`、查表端在这里，而**调用路径 `Event::from_dispatch_name` 不变**。
```

### `L337` — fn from_dispatch_name(name: &str) -> Option<Event>
- Scope: `impl Event`

```rust
/// 探针按 `0x3d38f0` 的 snake_case 订阅名查逻辑编号。实际派发取事件的判别值。
```

### `L346–L348` — type Callback = Box<dyn FnMut(&GraphwarEvent)>

```rust
// ---------------------------------------------------------------------------
// 6. `GraphwarEventHandler` 本体（T49：订阅表 + 投递泵，从 `_scaffold/root_wiring.rs` 搬回）
// ---------------------------------------------------------------------------
```

### `L353` — struct GraphwarEventHandler

```rust
/// 队列 Rc 和按事件判别值、订阅编号索引的两层散列表。见模块文档 §2b。
```

### `L370` — fn new(queue: Rc<RefCell<GraphwarEventQueue>>) -> Self
- Scope: `impl GraphwarEventHandler`

```rust
/// Windows RVA 0x136090。来参已持有队列的强引用。
```

### `L375` — fn subscribe_to_event(&mut self, name: &str, callback: Callback)
- Scope: `impl GraphwarEventHandler`

```rust
/// Linux 0x3d38f0。先取判别值和内表，0x3d4e15 才分配本次订阅编号。
```

### `L378` — inline: `panic!();`

```rust
// 0x3d469a, graphwar_event_handler.rs:454:17
```

### `L385–L386` — fn process_next_event(&mut self) -> Option<(GraphwarEvent, bool)>
- Scope: `impl GraphwarEventHandler`

```rust
/// 0x3d3770..0x3d38a4 的单次迭代。先结束队列的写借用，回调可以向同一队列追加。
/// 将已派发的事件一并交给仍显式消费事件的客户端或服务端。
```

### `L391` — fn process_next_event_if(
- Scope: `impl GraphwarEventHandler`

```rust
/// 观测宿主在派发前可略过建人请求。默认路径接受每条事件。
```

### `L405` — fn dispatch(&mut self, entry: &GraphwarEvent) -> bool
- Scope: `impl GraphwarEventHandler`

```rust
/// 处理已经出队的条目。回调可继续向同一队列追加新事件。
```

### `L416` — fn process_events(&mut self)
- Scope: `impl GraphwarEventHandler`

```rust
/// 原版 0x3d3630 持续泵送至主队列为空，不动暂存缓冲。
```

### `L426` — fn subscriber_count(&self, name: &str) -> usize
- Scope: `impl GraphwarEventHandler`

```rust
/// 以下是探针查询，不参与派发。
```

### `L433` — fn subscriber_ids(&self, name: &str) -> Vec<u32>
- Scope: `impl GraphwarEventHandler`

```rust
/// 按编号查看注册结果。运行时仍按散列表顺序分发。
```

### `L453` — fn dispatch_name(event: Event) -> Option<&'static str>

```rust
/// 仅用于展示派发名。事件泵直接按判别值查表。
```

### `L475–L476` — `mod tests > fn client_subscriptions_follow_the_linux_construction_order()`

```rust
// The installed vtables in fixtures/manager_callbacks.tsv have size 8.
// Check the environments stored in the event handler, including live TCP.
```

### `L497` — `mod tests > fn client_subscriptions_follow_the_linux_construction_order()`

```rust
// Other clients can subscribe concurrently. Only compare relative order.
```

### `L570–L571` — `mod recorded_removal_order > fn replay_the_fifteen_linux_callbacks_in_both_observed_orders()`

```rust
// Subscriber IDs increase in module registration order. Keep the real
// hashtable and callbacks, changing only their test-time visitation order.
```
