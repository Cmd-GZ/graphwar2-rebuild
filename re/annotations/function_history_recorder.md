# Reverse-Engineering Annotations: `src/function_history_recorder.rs`

- **Baseline source**: `master @ 670cee9f` (`src/function_history_recorder.rs`)
- **Current location**: `src/function_history_recorder.rs`
- **Migrated comment lines**: 169 full-line comments (94 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L104`

```rust
//! `function_history_recorder.rs` —— **函数历史记录器**（原版 `FunctionHistoryRecorder`）。
//!
//! # 它是什么
//!
//! 订阅 **`function_info_event`**（判别值 **35** = `0x8000_0000_0000_0023`）。
//! `corrected_function` 是 `Some` 且士兵归属表命中时，追加一条
//! **函数文本 + 玩家 ID + 士兵 ID**；`Some("")` 仍然记录，`None` 不记录。
//! 本模块只有 `new` / `handle_function_fire_event` / 订阅闭包三个源级函数。
//! 容量无上限、不去重；历史的显示模式在 `GraphwarPlayScreenControl` 中。
//!
//! > ⚠️ **2026-11-09（任务 77）口径裁决（G5）**：本文此前写"订阅 `function_fire_event`"，
//! > 常量也叫 `EVENT_FIRE_TAG`。**这是错的**：`docs/07` §7.2 的 72 条表里
//! > **33 = `function_fire_event`、35 = `function_info_event`**，而 x86 字节证据两边都指向 **35**：
//! >
//! > | 证据 | x86 指令 | 结论 |
//! > |---|---|---|
//! > | 订阅名 | `0x3f1141 lea rsi,[0x1bfccd]` + `0x3f114f mov edx,0x13`（19 字节） | 串 `0x1bfccd` = **`function_info_event`**；该串在全 `.text` **只有这一个引用点**（`addr_probe.py callers 0x1bfccd` = 1） |
//! > | 处理器判别闸 | `0x3f0e4e movabs r12,0x7fff…ffff` + `0x3f0e58 lea rax,[r12+0x24]` + `0x3f0e5d cmp [rsi],rax` | `isize::MAX + 0x24` = `0x8000_0000_0000_0023` = **35** |
//! > | tag 33 订阅范围（C-07 核清） | 22 个 manager 经 `GraphwarEventHandler::subscribe_to_event` 均**不**订阅 `function_fire_event`（tag 33），唯独本记录器订阅 `function_info_event`（tag 35）；但在 22 个 manager 之外，UI 侧 `GraphwarPlayScreenControl`（经 `GraphwarBackend::subscribe_to_event`）与 `GraphwarGameRecorder` 均订阅了 `function_fire_event`（tag 33），`GraphwarGameStateManager` 在三处发射 tag 33 | 22 个 manager 中仅本模块订阅 tag 35；tag 33 由 UI 与录像器消费 |
//! >
//! > ⇒ **裁决：本记录器订阅的是 `function_info_event`(35)。** 常量改为
//! > [`EVENT_FUNCTION_INFO_TAG`]（值不变，仍是 35）；[`EVENT_FIRE_TAG`] 保留为**旧名别名**
//! > （`tests/last_five.rs` 仍在用），并在文档里标"旧名，语义错"。
//! > 旧字段 `color` 的颜色推断已被 Windows 指令证伪：它实际是 `player_id`，见下文。
//!
//! # 3 个函数（arm64 2.0.60 未 strip，真名 + 真边界）
//!
//! | 函数 | arm64 2.0.60 | 字节 | x86 vaddr | 字节 | 判据 |
//! |---|---|---|---|---|---|
//! | `new` | `0x49d9a0` | 312 | **`0x3f10a0`** | 316 | 唯一订阅 `function_info_event` + 唯一 `subscribe` 调用 + 被 `0x517690` 的 `0x517e27` 调用；`alloc 0x48` = 16+8+48 |
//! | `handle_function_fire_event` | `0x49d71c` | 596 | **`0x3f0e40`** | 566 | `panic::Location` 3 个键 + 被调者（`String::clone` + `RawVec::grow_one` + 模块容器取值）；比值 0.81 |
//! | `subscribe_to_events_event_handler::{{closure}}` | `0x49d970` | 48 | **`0x3f1080`** | 32 | 闭包槽 `0x955050` 的 `+0x20` = `0x3f1080`，体内唯一 `lea rsi` 指 `0x3f0e40` |
//!
//! 另有 `drop_in_place<…>` 若干（含 `Vec<FunctionData>` 的 124 B）—— 那是编译器产物，不是源级方法。
//!
//! # x86 `0x3f0e40` 全解（**观测**，任务 77 逐条复核）
//!
//! ```text
//! 0x3f0e4e movabs r12, 0x7fffffffffffffff
//! 0x3f0e58 lea    rax, [r12 + 0x24]              ; = 0x8000_0000_0000_0023 (35)
//! 0x3f0e5d cmp    qword ptr [rsi], rax
//! 0x3f0e60 jne    0x3f0fee                        ; 不是 35 ⇒ panic!(…:78:18, Location 0x955038)
//! 0x3f0e69 lea    rax, [r12 + 1]                  ; = 0x8000_0000_0000_0000
//! 0x3f0e6e cmp    qword ptr [rsi + 0x20], rax     ; Option<String> 的 None niche ⇒ 直接 return
//! 0x3f0e7b mov    ebp, dword ptr [r15 + 0x38]     ; soldier id（FunctionInfo.owner_id）
//! 0x3f0e7f add    rdi, 0x28 ; call 0x46e580       ; 容器 Weak 升级 + 取 SoldierManager
//! 0x3f0eb1 cmp    qword ptr [rbx + 0x48], 0       ; 模块 +0x18 那张表的 items
//! 0x3f0ebc lea    rdi, [rbx + 0x50]               ; hasher = 表基 + 0x20
//! 0x3f0ec8 call   0x47dec0                        ; hash_one(&soldier_id)
//! 0x3f0f58 mov    eax, dword ptr [rcx + r8*8 - 4] ; 取 owner 玩家 ID
//! 0x3f0f69 call   [0x9ba8f0] -> 0x91e260          ; String::clone（事件 +0x20）
//! 0x3f0f83..0x3f0fc2                              ; Vec::push 一条 32 B 记录
//! ```
//!
//! 三个 `panic::Location` 就是这三处失败路径的坐标（[`LOCATIONS`]），本轮逐条复核：
//! `0x3f0ff5`→`0x955038`（`:78:18`，tag 闸）、`0x3f1007`→`0x955008`（`:66:123`）、
//! `0x3f1014`→`0x955020`（`:67:62`）。
//!
//! ## 48 B 布局（任务 77，逐位）
//!
//! ```text
//! new 0x3f10a0: alloc 0x48 = RcInner 16 + RefCell 8 + 48
//! 0x3f10df mov [rax+0x18], 0        ; M+0x00 = Vec cap  = 0
//! 0x3f10e7 mov [rax+0x20], 8        ; M+0x08 = Vec ptr  = 8（`Vec::new()` 的 dangling = align_of::<FunctionData>()）
//! 0x3f10ef mov [rax+0x28], 0        ; M+0x10 = Vec len  = 0
//! 0x3f10f7 mov [rax+0x30], rax      ; M+0x18 = 弱自句柄（盒基）
//! 0x3f10fb mov [rax+0x38], r12      ; M+0x20 = 事件通道 Rc（arg2）
//! 0x3f10ff mov [rax+0x40], r15      ; M+0x28 = 容器 Weak（arg3）
//! 0x3f110f mov [rax+0x10], -1       ; RefCell 借用字 = 写借；0x3f1160 inc 回 0
//! ⇒ 0x00..0x18 = `Vec`（cap/ptr/len 三字，顺序由 repr(Rust) 重排）、0x18 弱自句柄、
//!   0x20 事件通道、0x28 容器 Weak，共 0x30 = 48
//! ```
//!
//! ## Windows 字段与消费者（观测，指定 PE 的指令与 TypeId/vtable 闭环）
//!
//! `gw2/graphwarrust.dll` SHA-256
//! `ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8`，基址 `0x180000000`。
//! writer `0x180102230`：`0x18010226b` 取 `FunctionInfo.owner_id`（士兵），
//! `0x180102272` 取 `SoldierManager`；其 TypeId/vtable 析构符号确认模块身份。
//! 查表命中后 `0x1801023c1` 写 `entry+0x18 = player_id`，
//! `0x1801023c6` 写 `entry+0x1c = soldier_id`；查不到归属在 `0x18010234b` 返回。
//! 文本来自 `event+0x20` 的 `corrected_function: Option<String>`，并非原始输入文本。
//! 消费者 `GraphwarPlayScreenControl::process` 的 `0x180196486` 按 `player_id` 查名字，
//! 再由 formatter `0x180191ee0` 实时查颜色；历史条目不存颜色。
//! 完整证据在 `fixtures/windows_function_history_evidence.json`。
//!
//! # 容量与去重（这是任务问的两个点，**都有硬结论**）
//!
//! | 问题 | 结论 | 档位 | 证据 |
//! |---|---|---|---|
//! | 存多少条 | **没有上限，也没有预留容量** | **观测** | `new`（arm64 `0x49d9a0`）只 `__rust_alloc(0x48,8)` 造 `RcInner` 与 `__rust_alloc(8,8)` 存放捕获 `Weak` 的闭包，**没有**任何 `0x20*N` 的缓冲区分配；两条推送路径都是 `Vec::push` 语义（x86 `0x3f0f..` 里 `len == cap` 时调 `RawVec` 的 grow，arm64 直接 `RawVec::grow_one`）⇒ 从 0 涨起、按需翻倍 |
//! | 重复的函数会去重吗 | **不会** | **观测** | 推送前唯一查找以士兵 ID 为键取 owner，不比较历史文本。相同文本仍追加。 |
//!
//! # 历史读取（Windows 指令观测）
//!
//! 本模块只追加；读取位于 `GraphwarPlayScreenControl::process`（`0x1801954e0`）。
//! `0x180196486..0x1801964d4` 从 `ptr+len*32` 向前遍历到 `ptr`，使用完整历史逆序。
//! UI 初始模式为 recent(0)，切换 XOR 1 到 all(1)；recent 清空标签，all 在状态 2 时
//! 先显示当前回合士兵的函数，再显示全历史。没有第三个模式、历史容量或去重规则。
//! 三平台指令已证 `GraphwarFunctionInput` 零上下键历史回忆且零 `FunctionHistoryRecorder` 引用，唯一消费端为 `GraphwarPlayScreenControl` 的 `ViewFunctionsLabel`。
//!
//! # 地址约定
//!
//! `x86` 是 **ELF 虚地址**；Ghidra/REA 地址 = 本值 + `0x100000`。`arm64` 只用于定名。
```

## Item & Inline Reverse-Engineering Comments

### `L116` — struct Func

```rust
/// 一个源级函数在两侧的落点。
```

### `L119` — `struct Func`

```rust
/// arm64 2.0.60 的源级真名。
```

### `L121` — `struct Func`

```rust
/// arm64 2.0.60 地址。
```

### `L123` — `struct Func`

```rust
/// arm64 字节数。
```

### `L125` — `struct Func`

```rust
/// x86-64 目标的 ELF 虚地址（`None` = 该函数在 x86 侧被内联/未观测到）。
```

### `L127` — `struct Func`

```rust
/// x86 字节数（Ghidra 的函数体长度）。
```

### `L129` — `struct Func`

```rust
/// 判据。
```

### `L133` — const FUNCTIONS: [Func; 3] = [

```rust
/// 本模块 **3 个**源级函数（2.0.60 arm64 权威名单）。
```

### `L161–L164` — const LOCATIONS: [(u32, u32, u32, u32); 3] = [

```rust
/// `src/function_history_recorder.rs` 的全部 `panic::Location`：**3 个**，全在
/// `handle_function_fire_event`（x86 `0x3f0e40`）体内。
///
/// 字段：`(line, col, Location 结构体地址, 引用它的函数)`。
```

### `L171–L174` — const RECORD_SIZE: usize = 32

```rust
/// `FunctionData` 的字节数：**32**。
///
/// 真值：x86 `0x3f0e40` 的推送块逐个 `mov` ——
/// `0x00/0x08/0x10` 三个 8 字节 String 槽 + `0x18` 玩家 ID(u32) + `0x1c` 士兵 ID(u32)。
```

### `L176` — const TEXT_OFFSET: usize = 0

```rust
/// `text: String` 在记录里的偏移（24 字节）。
```

### `L178` — const PLAYER_ID_OFFSET: usize = 24

```rust
/// owner 玩家 ID：Windows `0x1801023c1` 写 `entry+0x18`。
```

### `L180` — const SOLDIER_ID_OFFSET: usize = 28

```rust
/// 原始士兵 ID：Windows `0x1801023c6` 写 `entry+0x1c`。
```

### `L183–L190` — const EVENT_FUNCTION_INFO_TAG: u64 = 0x8000_0000_0000_0023

```rust
/// 只处理这一个事件：**`function_info_event`**（判别值 **35**）。
///
/// 真值：`0x3f0e40` 开头 `movabs r12,0x7fff…ffff` / `lea rax,[r12+0x24]` /
/// `cmp [rsi],rax`，即判别值 **`0x8000_0000_0000_0023`**（enum 的 niche 编码：高位 + tag `0x23`）。
/// 不是这个 ⇒ 走 `panic!()`（`0x3f0fee`，Location `:78:18`）。
///
/// 名字：`docs/07` §7.2 的 72 条表里 **35 = `function_info_event`**；
/// 订阅名串也是它（`0x3f1141` 引 `0x1bfccd`）——见模块文档首段的口径裁决（任务 77）。
```

### `L193–L195` — const EVENT_FIRE_TAG: u64 = EVENT_FUNCTION_INFO_TAG

```rust
/// **旧名别名**（值相同 = 35），语义是错的：它指向 `function_info_event`，不是
/// `function_fire_event`(33)。保留只为 `tests/last_five.rs`；
/// 新代码用 [`EVENT_FUNCTION_INFO_TAG`]。
```

### `L198–L200` — const SUBSCRIPTION_NAME: &str = "function_info_event"

```rust
/// 本记录器**唯一**的订阅（`new` 的 `0x3f115a`）。
///
/// 事件名 19 字节（`0x3f114f mov edx,0x13`）、串在 `0x1bfccd`。
```

### `L202` — const SUBSCRIPTION_NAME_LEN: usize = 0x13

```rust
/// 订阅名的字节数（与 `mov edx,0x13` 对齐）。
```

### `L205–L207` — const OPTION_NONE: i64 = i64::MIN

```rust
/// `event + 0x20` 那个 `Option<String>` 的 "None" niche（`i64::MIN`）。
///
/// 真值：`0x3f0e6e` 的 `cmp QWORD PTR [rsi + 0x20], 0x8000000000000000` ⇒ 相等就 `return`。
```

### `L210` — const MAX_ENTRIES: Option<usize> = None

```rust
/// 历史上限：**没有**。
```

### `L213` — const DEDUP: bool = false

```rust
/// 去重：**没有**。
```

### `L216`

```rust
// 保留旧探针入口，实际客户端只装配下方的 FunctionHistoryRecorder。
```

### `L219` — struct FunctionData

```rust
/// 一条历史记录（`FunctionData`）：文本与两个实体 ID，不缓存名字或颜色。
```

### `L223` — `struct FunctionData`

```rust
/// `FunctionInfo.corrected_function` 的 `Some` 文本副本。
```

### `L225` — `struct FunctionData`

```rust
/// `SoldierManager` 以 `soldier_id` 查得的 owner 玩家 ID（`+0x18`）。
```

### `L227` — `struct FunctionData`

```rust
/// `FunctionInfo.owner_id`，实际为士兵 ID（`+0x1c`）。
```

### `L231` — struct FunctionHistoryRecorder

```rust
/// 客户端槽 #19。Linux 0x3f10df..0x3f10ff 的存储顺序，字段偏移相对 RcBox+0x18。
```

### `L241` — fn new(
- Scope: `impl FunctionHistoryRecorder`

```rust
/// Linux 0x3f10a0，arm64 0x49d9a0。只订阅 tag 35，回调持有弱引用。
```

### `L261` — `impl FunctionHistoryRecorder > fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler)`

```rust
// 0x3f115a → 闭包 0x3f1080 → WeakCaller::call 0x3d2520。
```

### `L267–L268` — fn handle_function_fire_event(&mut self, event: &GraphwarEvent)
- Scope: `impl FunctionHistoryRecorder`

```rust
/// 原版方法名来自 arm64 0x49d71c。Linux 0x3f0e40 实际匹配 FunctionInfo。
/// 错误变体在 0x3f0fee 进入 panic；None 在 0x3f0e72 提前返回，不查模块。
```

### `L283` — `impl FunctionHistoryRecorder > fn handle_function_fire_event(&mut self, event: &GraphwarEvent)`

```rust
// 0x3f0f46 未命中返回。只有命中后才克隆事件 +0x20 的文本（可以是空串）。
```

### `L290` — fn entries(&self) -> &[FunctionData]
- Scope: `impl FunctionHistoryRecorder`

```rust
/// 保留事件到达顺序。PlayScreen 显示时再逆序迭代并查询名字与颜色。
```

### `L297` — fn new(text: impl Into<String>, player_id: u32, soldier_id: u32) -> Self
- Scope: `impl FunctionData`

```rust
/// 造一条已解析归属的记录。
```

### `L303` — fn func(name: &str) -> Option<&'static Func>

```rust
/// 按名字查一条 [`FUNCTIONS`]。
```

### `L308` — fn size_ratio(f: &Func) -> Option<f64>

```rust
/// x86 与 arm64 的字节数比值（同源闸 `0.61–1.19`）。
```

### `L313` — fn is_function_info_event(tag: u64) -> bool

```rust
/// 事件是否属于本记录器（判别值比对）。
```

### `L318` — fn is_fire_event(tag: u64) -> bool

```rust
/// 旧名别名（语义同 [`is_function_info_event`]，保留给 `tests/last_five.rs`）。
```

### `L323` — fn is_absent(raw: i64) -> bool

```rust
/// 事件里那个 `Option<String>` 是否为 `None`（是 ⇒ 原版直接 `return`，不记录）。
```

### `L378` — fn new_subscribes_function_info_event_only()
- Scope: `mod inline_tests`

```rust
/// `new` 里那一条订阅在（`wired` 第一件）；发件箱恒空是**正面证据**（0x3f0e40 无 add_event）。
```

### `L390` — fn handler_gates_match_the_three_x86_checks()
- Scope: `mod inline_tests`

```rust
/// 三个闸：tag 35 才收、`None` 文本直接丢、其余全进（不去重、无上限）。
```

### `L394` — `mod inline_tests > fn handler_gates_match_the_three_x86_checks()`

```rust
// 闸①：tag 不是 35 ⇒ 原版 panic（0x3f0e60 → 0x3f0fee），本模型返回 false
```

### `L397` — `mod inline_tests > fn handler_gates_match_the_three_x86_checks()`

```rust
// 闸②：Option<String> 是 None ⇒ 原版直接 return（0x3f0e6e / 0x3f0e72）
```

### `L400` — `mod inline_tests > fn handler_gates_match_the_three_x86_checks()`

```rust
// 闸③：士兵查得玩家；Windows +0x18 是玩家 ID，不是旧推断的 RGB。
```

### `L404` — `mod inline_tests > fn handler_gates_match_the_three_x86_checks()`

```rust
// 不去重：同一条再来一次就是两条
```

### `L407` — `mod inline_tests > fn handler_gates_match_the_three_x86_checks()`

```rust
// 发方向：一条也不发
```

### `L412` — fn legacy_names_still_point_at_tag_35()
- Scope: `mod inline_tests`

```rust
/// 旧名别名与新名指向同一个值（35），裁决只改名字不改字节。
```
