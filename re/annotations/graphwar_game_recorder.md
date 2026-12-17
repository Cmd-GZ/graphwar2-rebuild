# Reverse-Engineering Annotations: `src/graphwar_game_recorder.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_game_recorder.rs`)
- **Current location**: `src/graphwar_game_recorder.rs`
- **Migrated comment lines**: 119 full-line comments (65 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L71`

```rust
//! 对局录像：`GraphwarGameRecorder` —— **把每条事件连同当时的 tick 写成 gzip JSONL**。
//!
//! 录制器订阅 32 个事件，收到时复制载荷并读取本地时钟。
//! 首次进入 EndingGame 和根节点的两个保存分支都会写入
//! `user://replays/<unix 秒>`。证据与复跑步骤见 tools/game_recorder_oracle.py。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! ## 1. Linux 与 Android 的三个入口
//!
//! | 函数 | arm64 vaddr / 字节 | x86 vaddr / 字节 | 源码行 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `new` | `0x3d7e3c` / 840 | `0x3d5260` / 1240 | — | `Rc::new` 缓冲 + 自指 `Weak` + 32 条订阅 | 逐位 |
//! | `subscribe_to_events` 闭包 | `0x3d7b54` / 744 | `0x3d4fa0` / 704 | `:107:105` `:108:41` | 记录 + 判 `EndingGame` 触发落盘 | 逐位 |
//! | `save_game` | `0x3d8184` / 2720 | `0x3d5740` / 2368 | `:150:81` `:156:74` | 建目录、拼名、gzip 写盘 | 逐位 |
//!
//! macOS 2.0.60 另有独立的 `save_event`。订阅闭包经 WeakCaller 传入该函数，
//! Linux 和 Android 的对应逻辑位于上表闭包内。见 `tools/macos_method_check.py`。
//! 闭包与 `save_game` 的 x86 尺寸比 = 0.95 / 0.87（闸 0.61–1.19），
//! 且两侧 Locations 逐枚相同 ⇒ 两个名字都是钉死的。
//! `new` 在 x86 侧不是"内联进宿主"（旧写法），它有**自己的 FDE**（`0x3d5260..0x3d5738`，0x4d8 字节）
//! —— 见 `docs/06-verification.md` (6-132.2)。
//!
//! ## 2. 数据结构（逐位）—— 0x50 是 **`RcInner`**，结构体本身是 **0x38**
//!
//! ```text
//! GraphwarGameRecorder                              ; size_of = 0x38 = 56
//!   +0x00 : Vec<EventInfo>                         ; 24B；字段序 cap/ptr/len = +0x00/+0x08/+0x10
//!   +0x18 : Weak<RefCell<GraphwarGameRecorder>>    ; **自指** Weak（new 里 Rc::downgrade 自己）
//!   +0x20 : Rc<RefCell<GraphwarEventQueue>>        ; new 的实参 2（直接存，不拆）
//!   +0x28 : Weak<RefCell<GraphwarModuleContainer>> ; new 的实参 3（取 tick 走它的 get_module_wk）
//!   +0x30 : u8                                     ; 上一条 GameStateInfo 的 game_state，初值 8
//!
//! RcInner<RefCell<GraphwarGameRecorder>>            ; __rust_alloc(0x50, 8) 的那个 0x50
//!   +0x00 : strong = 1
//!   +0x08 : weak   = 1 + 1（自指 Weak）+ 32（32 个闭包各 clone 一份）
//!   +0x10 : RefCell 借用标志（构造期与闭包内 = -1 = 独占借用）
//!   +0x18 : GraphwarGameRecorder（上面那个 0x38）
//!
//! EventInfo = { event: GraphwarEvent /*0x48 字节*/, tick: u32 }  ; 0x50 = 80 字节
//! ```
//!
//! **`0x50` 的口径**（T78 记成"结构体尺寸 0x50 = 3×24B 字段 + byte@0x48"，本轮改正）：
//! `0x50 = 0x10（strong+weak）+ 0x08（RefCell 借用标志）+ 0x38（结构体）`。
//! ⇒ 结构体从 RcInner 的 `+0x18` 开始，所以 `last_state` **在结构体内是 `+0x30`、
//! 从 RcInner 基址算是 `+0x48`** —— 旧文档写的 `+0x48` 是后一个口径，两个都对，混着写才成了矛盾。
//!
//! 逐条证据（x86 = 本机 `2026-08-28` 构建，arm64 = 2.0.60 未 strip 构建，两架构布局相同）：
//!
//! | 结论 | 指令 / 数据 |
//! |---|---|
//! | 尺寸 0x50 且是 `RcInner` | x86 `0x3d528c mov edi,0x50` + `0x3d5291 mov esi,8` → `__rust_alloc`；`0x3d52d8 mov qword [rax],1`（strong=1）；`0x3d52a8 mov qword [rax+8],2`（weak=2 = 1+自指）；arm64 `Rc::drop_slow` 里 `mov w1,#0x50` 的 `__rust_dealloc` 由 **weak 归零**触发 ⇒ 该窗口是 RcInner |
//! | 结构体 = 0x38（56） | ① `0x50 - 0x10 - 0x08 = 0x38`；② `GraphwarModuleContainer` 注册表 `add_module` 的 size 实参 **56**（`src/graphwar_module_container.rs:396`）；③ arm64 `drop_in_place<RefCell<GraphwarGameRecorder>>`（`0x4b2864`）里 `ldr x0,[x19,#0x20]`/`ldr x0,[x19,#0x30]`/`ldur x8,[x19,#0x8]` 三个字段偏移只在 0x38 下自洽 |
//! | `Vec<EventInfo>` 在结构体 `+0x00` | 闭包 `0x3d5049 lea r12,[rbx+0x18]` 作为 `grow_one` 的 `&Vec`；`0x3d5090 mov r13,[rbx+0x28]` = len、`0x3d5094 cmp r13,[rbx+0x18]` = cap、`0x3d50a3 mov rax,[rbx+0x20]` = ptr；元素步长 `lea rcx,[r13*4]; add rcx,r13; movups …[rax+rcx*?]` = 5·len·16 = `0x50` |
//! | `+0x18` = 自指 `Weak<RefCell<Self>>` | x86 `new` `0x3d52c8 mov qword [rax+0x30], rax`（写入的就是 RcInner 基址）；`0x3d5658 inc qword [rbx+8]`（每次订阅一次 `Weak` clone）；arm64 符号表 `drop_in_place<alloc::rc::Weak<RefCell<GraphwarGameRecorder>>>`（`0x417434`）+ `Rc::drop_slow<RefCell<GraphwarGameRecorder>>`（`0x41c228`）在 `+0x30`（= 结构体 `+0x18`）读的就是这个 Weak |
//! | `+0x20` = `Rc<RefCell<GraphwarEventQueue>>` | `0x41c228` 在 `+0x38`（= 结构体 `+0x20`）做 `dec` 后调 `0x41a4b8`，而后者 `drop_in_place<RefCell<GraphwarEventQueue>>` + `dealloc(0x58)` ⇒ `RcInner<RefCell<GraphwarEventQueue>>` = 0x58；`new` 实参 1（x86 `rsi` / arm64 `x1`）直接写进这里 |
//! | `+0x28` = `Weak<RefCell<GraphwarModuleContainer>>` | 闭包 `0x3d500a lea rdi,[rbx+0x40]`（= 结构体 `+0x28`）传进 `GraphwarModuleContainer::get_module_wk`，而它第一句 `ldr x20,[x0]` + `cmn x20,#-1` 就是读一个 `Weak`；`Weak::drop` 的 `dealloc` 尺寸 **0x48** ⇒ `RcInner<RefCell<GraphwarModuleContainer>>` = 0x48 ⇒ 容器 = `0x30` = `HashMap<TypeId, Rc<dyn Any>>`（`src/graphwar_module_container.rs:546` 的 48 字节） |
//! | `+0x30` = `u8` 状态，初值 **8** | x86 `0x3d52d4 mov byte [rax+0x48], 8`、闭包 `0x3d510a cmp byte [rbx+0x48],6` / `0x3d51a3 mov byte [rbx+0x48],6` / `0x3d5141 mov byte [rbx+0x48],bpl`；arm64 `0x3d7fd0 strb w23,[x0,#0x48]` / `0x3d7c80 ldrb w8,[x19,#0x48]` |
//!
//! ## 3. 订阅与写入
//!
//! 〔观测〕Linux `0x515611..0x515660` 在 22 个客户端模块之后创建并注册录制器。
//! `0x3d5260` 和 arm64 `0x3d7e3c` 登记的顺序一致，见 `SUBSCRIPTIONS`。
//! 32 个闭包都经过同一实现。原版仅在弱引用失效时退出。已取得录制器却找不到
//! 时钟时会进 `0x3d51c2` 的 panic 分支，对应源码第 107 行。
//!
//! 〔逐位〕Linux `0x3d5740` 逐行序列化 80 字节的 EventInfo，末行也带换行。
//! `0x3d5c1d` 和 `0x3d5c3d` 的压缩参数均为 6。目录和时钟由宿主提供，文件
//! 打开成功后执行一次 store_buffer，再调用 close。即使打开失败也清空 Vec。
//! 回放读取入口为 `0x3d7950`，另见 graphwar_replay_reader。
```

## Item & Inline Reverse-Engineering Comments

### `L85` — const REPLAY_DIR: &str = "user://replays/"

```rust
/// 录像目录（含结尾斜杠，长度 15）。
```

### `L88` — const EVENT_INFO_STRIDE: usize = 0x50

```rust
/// `EventInfo` 在内存里的步长（`0x50`）。
```

### `L91` — const GRAPHWAR_EVENT_SIZE: usize = 0x48

```rust
/// `GraphwarEvent` 的字节数（`EventInfo` 里事件本体占的部分）。
```

### `L94–L98` — const RECORDER_SIZE: usize = 0x38

```rust
/// `size_of::<GraphwarGameRecorder>()` = **56**（逐位）。
///
/// 来源三条：`__rust_alloc(0x50,8)` 的是 `RcInner`（`0x50 - 0x10 - 0x08 = 0x38`）、
/// `add_module` 的 size 实参 56（`src/graphwar_module_container.rs:396`）、
/// 以及 arm64 `drop_in_place<RefCell<GraphwarGameRecorder>>` 的字段偏移。
```

### `L101` — const REFCELL_RECORDER_SIZE: usize = 0x40

```rust
/// `size_of::<RefCell<GraphwarGameRecorder>>()` = `借用标志(8) + 结构体(0x38)`。
```

### `L104–L107` — const RC_INNER_SIZE: usize = 0x50

```rust
/// `RcInner<RefCell<GraphwarGameRecorder>>` 的字节数 = `strong(8) + weak(8) + 0x40`。
///
/// 这就是 `new` 开头 `__rust_alloc(0x50, 8)`（x86 `0x3d528c`）的真实含义 ——
/// **不是**结构体尺寸。
```

### `L110` — const OFFSET_LAST_STATE: usize = 0x30

```rust
/// `last_state` 在**结构体内**的偏移（从 `RcInner` 基址算是 `0x48`）。
```

### `L113` — const SUBSCRIPTIONS: [&str; 32] = [

```rust
/// 32 条订阅名，顺序与两份原版构造器的实际调用序一致。
```

### `L149` — const STATE_ENDING_GAME: u8 = GameState::EndingGame as u8

```rust
/// 触发落盘与清空的两个游戏状态。
```

### `L150` — inline: `pub const STATE_ENDING_GAME: u8 = GameState::EndingGame as u8;`

```rust
// 6
```

### `L151` — inline: `pub const STATE_SETUP: u8 = GameState::Setup as u8;`

```rust
// 1
```

### `L153–L157` — const INITIAL_LAST_STATE: u8 = 8

```rust
/// `last_state` 的初值 —— **8**（逐位：x86 `0x3d52d4 mov byte [rax+0x48], 8`、
/// arm64 `0x3d7fd0 strb w23, [x0, #0x48]`）。
///
/// `GameState` 只有 0..=7 八个变体 ⇒ 8 是"还没见过任何状态"的哨兵；
/// 闭包里对它的比较只有 `== 6` 与 `== 1` 两处，所以取任何 ∉{1,6} 的初值行为相同。
```

### `L160–L161` — struct EventInfo

```rust
/// Linux 0x3d5044 clones the event, 0x3d508b writes the clock at +72.
/// The JSONL serializer visits the event before the tick (0x3d59bf, 0x3d59e6).
```

### `L179` — fn compress_replay(text: &[u8]) -> Vec<u8>

```rust
/// 0x3d5c1d, 0x3d5c3d. A single stream receives the complete UTF-8 buffer.
```

### `L186–L187` — struct GraphwarGameRecorder

```rust
/// 0x3d5260. +48 is initially 8. Option<GameState> is inferred from that
/// extra value and the absence of any separate validity flag.
```

### `L215` — fn new_with_storage<S: ReplayStorage + Clone + 'static>(
- Scope: `impl GraphwarGameRecorder`

```rust
/// 支持只在内存中观测写入的测试存储。生产订阅只捕获一个弱引用。
```

### `L262` — fn save_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarGameRecorder`

```rust
/// macOS x86_64 0x4b250 → 0x6d3a0 → 0x4c5f0，arm64 0xecd10 → 0x2047c → 0xef710。
```

### `L268` — `impl GraphwarGameRecorder > fn save_event_with_storage(&mut self, event: &GraphwarEvent, storage: &impl ReplayStorage)`

```rust
// 0x3d500e..0x3d5038。升级成功后才读第 1 槽的时钟。
```

### `L275` — fn detached() -> Self
- Scope: `impl GraphwarGameRecorder`

```rust
/// Standalone buffer for inspecting a decoded event sequence.
```

### `L327–L328` — `impl GraphwarGameRecorder > fn record_with_storage(`

```rust
// 0x3d519f updates the state before calling save_game, even on
// open failure. Setup directly after EndingGame drops itself too.
```

### `L347–L348` — fn save_game(&mut self, storage: &impl ReplayStorage)
- Scope: `impl GraphwarGameRecorder`

```rust
/// 0x3d5740. Also called by two root-node paths, independently of
/// the edge triggered by GameStateInfo.
```

### `L356–L357` — `impl GraphwarGameRecorder > fn save_game(&mut self, storage: &impl ReplayStorage)`

```rust
// Both exits drop all elements, retaining the Vec allocation.
// Failed open at 0x3d5b3f, after close at 0x3d5e3a.
```

### `L367` — fn recorder_layout_matches_the_binary_window()
- Scope: `mod layout_pins`

```rust
/// 结构体 5 个字段的偏移与总尺寸（模块文档 §2 那张表的机检版）。
```

### `L386` — `mod layout_pins > fn recorder_layout_matches_the_binary_window()`

```rust
// `Vec<EventInfo>` 自己占 24 字节 ⇒ 下一个字段必须正好接在 +0x18。
```

### `L393` — fn rust_alloc_0x50_is_the_rc_inner_not_the_struct()
- Scope: `mod layout_pins`

```rust
/// `__rust_alloc(0x50, 8)` 的 **0x50 是 RcInner，不是结构体**（本轮最关键的更正）。
```

### `L400` — `mod layout_pins > fn rust_alloc_0x50_is_the_rc_inner_not_the_struct()`

```rust
// RcInner = { strong, weak, value }
```

### `L406–L407` — `mod layout_pins > fn rust_alloc_0x50_is_the_rc_inner_not_the_struct()`

```rust
// 从 RcInner 基址算 last_state 才落在 `+0x48`（旧文档的口径）：
// value(RefCell) 在 +0x10，结构体在 +0x18，结构体内的 +0x30。
```

### `L420` — fn new_wires_self_weak_queue_container_and_32_subscriptions()
- Scope: `mod layout_pins`

```rust
/// `new` 的三条接线（自指 Weak / 队列 Rc / 容器 Weak）+ 32 条订阅真的落到 handler 上。
```

### `L428` — `mod layout_pins > fn new_wires_self_weak_queue_container_and_32_subscriptions()`

```rust
// `Rc::weak_count` = 原始 weak 计数 - 1（强引用自带的那个"隐式 weak"）。
```

### `L432` — `mod layout_pins > fn new_wires_self_weak_queue_container_and_32_subscriptions()`

```rust
// 自指 Weak：upgrade 出来的就是同一个 Rc（原版 `[rax+0x30] = rax`）。
```

### `L439` — `mod layout_pins > fn new_wires_self_weak_queue_container_and_32_subscriptions()`

```rust
// 队列是**同一个** Rc（原版直接存实参，不拆不 clone 内容）。
```

### `L441` — `mod layout_pins > fn new_wires_self_weak_queue_container_and_32_subscriptions()`

```rust
// 容器 Weak 能 upgrade 回同一个。
```

### `L449` — `mod layout_pins > fn new_wires_self_weak_queue_container_and_32_subscriptions()`

```rust
// 32 条订阅各一次（原版 0x3d80c4 调 32 次 subscribe_to_event）。
```
