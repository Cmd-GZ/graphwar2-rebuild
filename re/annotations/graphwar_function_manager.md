# Reverse-Engineering Annotations: `src/graphwar_function_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_function_manager.rs`)
- **Current location**: `src/graphwar_function_manager.rs`
- **Migrated comment lines**: 398 full-line comments (204 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L140`

```rust
//! 原版 `GraphwarFunctionManager`：按士兵维护输入、修正函数、点列和更新时间。
//!
//! Linux 实测入口见 `tools/function_manager_oracle.py`，文本夹具见
//! `fixtures/function_manager_truth.jsonl`。装配探针 `FunctionTable` 只投射部分字段，
//! 对局和回放走 `GraphwarFunctionManager` 本体。
//!
//! # 一、这个模块里有什么（`观测`，arm64 2.0.60 `.symtab` 原文）
//!
//! | 函数 | arm64 | x86 2.0.60 | `panic::Location` |
//! |---|---|---|---|
//! | `GraphwarFunctionManager::set_function` | `0x488a9c` (1460) | `0x455e30` | `src/graphwar_function_manager.rs:152:105` |
//! | `GraphwarFunctionManager::get_function` | `0x4887f4` (680) | `0x455b60` | `:165:26` |
//! | `GraphwarFunctionManager::get_function_text` | `0x489050` (552) | `0x4565f0` | `:169:26` |
//! | `GraphwarFunctionManager::set_function_active_tick` | `0x4895ec` (620) | `0x456b80` | `:181:41` |
//! | `GraphwarFunctionManager::set_function_points` | `0x489278` (884) | `0x456810` | `:192:41` |
//! | `GraphwarFunctionManager::get_active_functions_on_tick` | `0x489858` (416) | `0x456df0` | `:208:37` |
//! | `GraphwarFunctionManager::get_active_functions_on_tick_no_fade` | `0x4899f8` (416) | `0x456f80` | `:213:37` |
//! | `GraphwarFunctionData::get_function` | `0x488460` (376) | `0x4558c0` | 无锚，GOT `0x9bacc0` |
//! | `GraphwarFunctionData::set_function` | `0x4885d8` (204) | `0x51a93d` 写表 | 无锚，Linux 仅观测到内联路径 |
//! | `GraphwarFunctionData::get_function_fade_on_tick` | `0x4886a4` (336) | `0x455a40` | 无锚，GOT `0x9bbd08` |
//! | `GraphwarFunctionManager::new` | **内联**（见 §三） | **内联** `0x5236e0` | — |
//!
//! arm64 侧另有 `GraphwarFunctionManager::new::{{closure}}` 的 **drop glue**
//! `0x4168f0`（128 B，与障碍管理器那个被 LLVM 合并成同一份），说明构造走的是
//! `Rc::new_cyclic`（闭包型工厂），因此**没有独立的 `new` 符号**。
//!
//! # 二、32 字节 = 4 个 8 字节字段（`观测`，三份构建逐偏移一致）
//!
//! | 偏移 | 宽 | 类型 | 证据（指令地址） | 档位 |
//! |---|---|---|---|---|
//! | `+0x00` | 8 | `Weak<RefCell<GraphwarFunctionManager>>`（弱自句柄） | 构造点把 **`RcBox` 指针本身**写进该槽：arm64 `0x419d44` `stp xzr, x19, [x19, #0x10]`（第 2 字 = `RcBox+0x18` = `m+0x00`）、x86 `0x5237f3` `mov [rbx+0x18], rbx`、Windows DLL `0x18013f476` `mov %rsi,0x18(%rsi)`；析构把它交给 `drop_in_place<Weak<RefCell<GraphwarFunctionManager>>>`（arm64 `0x419df0`、DLL `0x18013f4f9`） | **观测** |
//! | `+0x08` | 8 | `Rc<RefCell<GraphwarEventQueue>>` | `set_function` 读它 → `+0x10` 是 `RefCell` 借用位（写 `-1`）→ `+0x18` 当 `&mut GraphwarEventQueue` 传给 `GraphwarEventQueue::add_event`：arm64 `0x488dc4` → `0x488e30`（`bl 0x3d7a40`，符号名 = `add_event`）；x86 `0x4562e8` → `0x45638f`（GOT `0x9bac80`）；`set_function_active_tick` 同（arm64 `0x489708`、x86 `0x456ce1`）。构造点第二字（arm64 闭包参数 `x20`）、析构做 `Rc` 强计数 `-1`/`drop_slow` | **观测** |
//! | `+0x10` | 8 | `Weak<RefCell<GraphwarModuleContainer>>` | `set_function` 把 `self+0x10` 当 `&Weak` 传给 `GraphwarModuleContainer::get_module_wk`：arm64 `0x488ac0` `add x0, x0, #0x10` → `bl 0x4a34c4`（该函数第一句 `ldr x20,[x0]` + `cmn x20,#1` = `Weak::new` 哨兵判定）；x86 `0x455e5a` → `call 0x46d040`。析构 `drop_in_place<Weak<RefCell<GraphwarModuleContainer>>>`（arm64 `0x419dcc`、DLL `0x18013f4e2`） | **观测** |
//! | `+0x18` | 8 | `Arc<Mutex<GraphwarFunctionData>>` | 7 个方法都读这个槽：arm64 `0x488814` / `0x488c48` / `0x489068` / `0x489298` / `0x489608` / `0x48986c` / `0x489a0c`；x86 `0x455b74` / `0x456604` / `0x45682b` / `0x456b9e` / `0x456e03` / `0x456f93`。`ArcInner` 布局 `{strong@0, weak@8, Mutex@0x10}`，`std::sync::Mutex` 的锁字在 `+0x10`、中毒位 `+0x14`、数据 `+0x18`（arm64 `ldaxr w9,[x+0x10]`、`ldrb w8,[x+0x14]`；x86 `lock cmpxchg dword [x+0x10]`）；析构 `Arc::drop_slow` | **观测** |
//!
//! **尺寸的两条独立证据**（都不依赖 `docs` 里的 vtable 表）：
//!
//! 1. `Rc<RefCell<GraphwarFunctionManager>>` 的 `RcBox` 分配是 **`0x38` = 56 = 24 + 32**
//!    （arm64 `0x419ca4` `mov w0, #0x38`；x86 `0x523704` `mov edi, 0x38`；
//!    DLL `0x18013f381` 同一常量，且错误路径 `0x18013f4a2` 的 `handle_alloc_error(size=0x38)` 对得上）；
//! 2. `add_module` 的 `dyn Any` vtable 第 1 字 = `size_of::<RefCell<M>>()` = **40** = 32 + 8（`docs/16-client.md` §41.2 第 8 行，两架构逐字相同）。
//!
//! # 三、`new` 在哪、实参是什么（`观测`）
//!
//! 原版没有独立的 `new` 符号——构造被**整个内联**进 `Rc::…::new_cyclic_in` 里：
//!
//! | 构建 | 构造体地址 | 说明 |
//! |---|---|---|
//! | arm64 2.0.60 | `0x419c80`（`Rc<T,A>::new_cyclic_in`，416 B） | 客户端 `0x40a158`、服务端 `0x4840a8` 调用 |
//! | x86 2.0.60 | `0x5236e0`（FDE 到 `0x5238b6`，470 B） | 客户端 `0x517b9f`、服务端 `0x4510af` 调用，见 `fixtures/cyclic_sites.tsv` |
//! | Windows 2.0.60 DLL | `0x18013f360` | `GraphwarFunctionManager::new`（`0x1800d9ab0`）是个 16 B 的 thunk，只做 `jmp` |
//!
//! 三份构建的字段写入顺序**完全一致**（`movq %rsi,0x18(%rsi)` / `mov %rdi,0x20(%rsi)` /
//! `mov %rbx,0x28(%rsi)` / `mov %rax,0x30(%rsi)`），即
//! `new(event_queue: Rc<RefCell<GraphwarEventQueue>>, container: Weak<RefCell<GraphwarModuleContainer>>)`
//! ——两个实参就是管理器里 `+0x08` / `+0x10` 两个字段，弱自句柄由 `Rc::new_cyclic` 的
//! `&Weak` 直接给出（所以 `+0x00` 里存的就是 `RcBox` 地址，见上表）。
//!
//! # 四、内层 `GraphwarFunctionData` = 48 字节（`观测`），就是一个 `HashMap<u32, FunctionState>`
//!
//! `ArcInner<Mutex<GraphwarFunctionData>>` 的分配是 **`0x48` = 72 = 16 + 8 + 48**
//! （arm64 `0x419d2c`、x86 `0x5237aa`、DLL `0x18013f42e`，三份都是这个常量）⇒ 内层 **48 字节**。
//! 48 = `HashMap<u32, _>` 的固定尺寸（`RawTable` 32 + `RandomState` 16），字段偏移也逐字对上：
//!
//! | `Data+` | 内容 | 证据 |
//! |---|---|---|
//! | `+0x00` | `RawTable.ctrl` | `ldp x9, x10, [x21, #0x18]`（arm64 `0x4898ac`）；x86 `mov r13,[r15+0x18]` |
//! | `+0x08` | `RawTable.bucket_mask` | 同上第 2 字 |
//! | `+0x10` | `RawTable.growth_left` | `cmp qword [r15+0x30], 0`（DLL `0x1800d9538` 一带） |
//! | `+0x18` | `RawTable.items` | 同上 |
//! | `+0x20` | `RandomState`（16 B） | `lea rdi, [r15+0x38]` = `&hasher`（`H` 前缀的 `hash_one` 调用点） |
//!
//! **观测**：Linux `0x456165..0x4561c7` 搬运 7 个 16 B 块，`0x4561db` 写表。
//! 桶宽 0x78，+0x00 为 u32 士兵 ID，+0x08 起 112 B 为值。**下表以值为基址**，
//! 下文谓词汇编用桶基址，相差 8 B。字段的原始拼写未知。
//!
//! | 值偏移 | 桶偏移 | 实测内容 |
//! |---|---|---|
//! | +0x00 | +0x08 | 解析 corrected_function 或空串所得的 token 序列 |
//! | +0x18 | +0x20 | 输入文本 |
//! | +0x30 | +0x38 | 可空的修正文本 |
//! | +0x48 | +0x50 | 可空点列。+0x58、+0x60 为指针、长度（桶偏移） |
//! | +0x60 | +0x68 | 更新 tick，读自 `0x455e85` |
//! | +0x68 | +0x70 | 激活 tick，判别字和 u32 分别写于 `0x456c9c/0x456ca0` |
//!
//! # 五、事件顺序与载荷（观测）
//!
//! 三个 setter 在持锁时经 GOT `0x9bac80` 进入 `0x3d3530`。偏移相对事件起点。
//!
//! | 调用地址 | 事件 | 载荷与时序 |
//! |---|---|---|
//! | `0x45638f` | FunctionInfo (35) | +8 原文、+0x20 修正文本、+0x38 士兵 ID。先写表，更新 tick 仅在表内 |
//! | `0x456ce1` | FunctionActive (36) | +8 士兵 ID、+0x0c 激活 tick。先写表，None 不入队 |
//! | `0x4569e1` | FunctionPoints (37) | +8 首点 x、+0x10 首点 y、+0x18 末点 x、+0x20 士兵 ID。先入队再替换点列，None 和空列仅替换 |
//!
//! 后两项未命中既有士兵 ID 时无操作。未观测到这七个方法使用 +0x00 的弱自句柄。
//!
//! # 六、活跃窗口与淡出（Linux `0x3be540` / `0x3bf620` / `0x455a40`）
//!
//! 谓词先检查两个 Option。`30·d` 和 `len + 1800` 按 u32 回绕；淡出函数
//! 使用 `floor(len / 30)`，不做这次乘法。不同哈希种子只比较 ID 集合。
//!
//! | 函数 | 地址 | 算式（原版指令） |
//! |---|---|---|
//! | `get_active_functions_on_tick` | `0x456df0` → 内联谓词 `0x3be540` | `+0x70 == 1` ∧ `+0x50 != i64::MIN` ∧ `tick > active_tick`（**严格**）∧ `30·d < len + 1800` |
//! | `get_active_functions_on_tick_no_fade` | `0x456f80` → 谓词 `0x3bf620` | 同上，但末项是 `30·d < len`（**没有** `+1800` 的尾巴） |
//! | `get_function_fade_on_tick` | **`0x455a40`** | 前三个条件不满足 ∨ `d ≤ len/30` ⇒ **`1.0`**；否则 `max(0.0, 1.0 − (d − len/30)/60)` |
//!
//! 关键指令（`0x3be5e6`–`0x3be613`，`get_active_functions_on_tick` 的过滤循环体）：
//!
//! ```text
//! 3be5e6  cmpl $0x1,-0x8(%rbp,%rcx,1)   ; bucket+0x70 == 1
//! 3be5f0  cmp  %r13,-0x28(%rcx)         ; r13 = 0x8000_0000_0000_0000 = i64::MIN
//! 3be5f6  mov  %eax,%edx / sub -0x4(%rcx),%edx   ; d = tick - bucket+0x74（u32）
//! 3be5fb  jbe  skip                     ; tick <= active_tick ⇒ 不在场（**严格大于**）
//! 3be5fd  mov  -0x18(%rcx),%rdi         ; len = bucket+0x60（u32）
//! 3be601  lea  (%rdx,%rdx,1),%r8d / shl $5,%edx / sub %r8d,%edx   ; 30·d
//! 3be60b  add  $0x708,%edi              ; len + 1800（0x708）
//! 3be611  cmp  %edi,%edx / jae skip     ; 30·d >= len+1800 ⇒ 不在场
//! ```
//!
//! 淡出（`0x455a40`，全部指令）：
//!
//! ```text
//! 455afc  cmpl $0x1,-0x8(%rcx) / jne  default   ; +0x70 != 1 ⇒ 1.0
//! 455b04  cmp  %rax,-0x28(%rcx) / jo   default  ; +0x50 == i64::MIN ⇒ 1.0
//! 455b0a  sub  -0x4(%rcx),%ebx / jbe   default  ; d <= 0 ⇒ 1.0
//! 455b0f  mov  -0x18(%rcx),%rax / mov %eax,%eax  ; len（u64 → 截成 u32）
//! 455b15  mov  $0x88888889,%ecx / imul %rax,%rcx / shr $0x24,%rcx  ; len/30（无符号）
//! 455b22  sub  %ecx,%ebx / jbe  default          ; d <= len/30 ⇒ 1.0（还在揭示）
//! 455b29  cvtsi2sd %rbx,%xmm0
//! 455b2e  divsd  0x19fab0,%xmm0                  ; 0xc04e… = **-60.0**
//! 455b36  addsd  0x19f570,%xmm0                  ; 0x3ff0… = **1.0**
//! 455b42  maxsd  %xmm1,%xmm0                     ; max(alpha, 0.0)；xmm1 = 0
//! 455b48  default: movq 0x19f570,%xmm0 ⇒ 1.0
//! ```
//!
//! 未回绕时最后一个活跃 d 是 `floor((len+1799)/30)`。例如 30 点最后一帧
//! 是 d=60，31 点最后一帧是 d=61，后者的 alpha 已为零。
//! `GraphwarPlane::draw` 在 `0x4b6a0e` 提交淡出系数，在 `0x4b6418` 移除离场曲线。
```

## Item & Inline Reverse-Engineering Comments

### `L155–L166` — struct FunctionState

```rust
/// `FunctionState` 是本仓给 112 字节值结构取的名字，字段偏移见 §四。
///
/// `tools/function_data_oracle.py` 在两端实测字段偏移、所有权和缺失值。
/// 首字段与 `Vec<Token>` 同布局，沿用解析器返回类型 `MathFunction` 属推断。
/// 其余字段的原名未知。
/// - `function: MathFunction`（24 B）：`MathFunction::new(corrected_function.unwrap_or(""))` 解析结果；
/// - `function_text: Option<String>`（24 B）：玩家输入的原始函数文本；
/// - `corrected_function_text: Option<String>`（24 B）：修正后的函数文本；
/// - `points: Option<Vec<(f64, f64)>>`（24 B）：传入的弹道点列；
/// - `update_tick: Option<u32>`（8 B）：`set_function` 时从 `GraphwarTickHandler` 读取的更新 tick；
/// - `active_tick: Option<u32>`（8 B）：`set_function_active_tick` 写入的发射激活 tick。
/// 总计 24×4 + 8×2 = 112 字节，`(u32, FunctionState)` 桶步长为 120 字节。
```

### `L179` — const SIZE: usize = std::mem::size_of::<FunctionState>()
- Scope: `impl FunctionState`

```rust
/// 原版结构总大小（112 B）。
```

### `L183–L188` — struct GraphwarFunctionData

```rust
/// 原版 `GraphwarFunctionData`（**48 字节**，`观测`）= 一张 `HashMap<u32, FunctionState>`。
///
/// 证据：`ArcInner<Mutex<GraphwarFunctionData>>` 的分配常量 `0x48` = 72 = 16 + 8 + 48
/// （arm64 `0x419d2c` / x86 `0x5237aa` / DLL `0x18013f42e`），且 4 组字段偏移
/// （`+0x00` ctrl、`+0x08` bucket_mask、`+0x10` growth_left、`+0x18` items、`+0x20` hasher）
/// 与 `HashMap` 逐字对上。**没有**额外字段。
```

### `L191` — `struct GraphwarFunctionData`

```rust
/// `士兵 id → 状态`（键宽 4 字节：bucket 里 key 在 `+0x00`，值 112 B）。
```

### `L196` — fn new() -> Self
- Scope: `impl GraphwarFunctionData`

```rust
/// 对应原版 `GraphwarFunctionData::new`。
```

### `L201–L202` — fn set_function(&mut self, owner_id: u32, function: MathFunction)
- Scope: `impl GraphwarFunctionData`

```rust
/// Android `0x4885d8` 接管函数的缓冲区，同时清掉旧文本、点列和两个 tick。
/// Linux `0x51a93d` 和 `0x4561db` 共用 `0x4413b0` 插表，后者也能写入完整元数据。
```

### `L217` — fn get_function(&self, owner_id: u32) -> Option<MathFunction>
- Scope: `impl GraphwarFunctionData`

```rust
/// Linux `0x4558c0`、Android `0x488460`。缺项返回 None，空函数仍返回独立的 Some。
```

### `L222` — fn clear_functions(&mut self)
- Scope: `impl GraphwarFunctionData`

```rust
/// 对应原版 `GraphwarFunctionData::clear_functions`。
```

### `L227` — fn get_function_text(&self, owner_id: u32) -> Option<String>
- Scope: `impl GraphwarFunctionData`

```rust
/// 对应原版 `GraphwarFunctionData::get_function_text`。
```

### `L234` — fn get_corrected_function_text(&self, owner_id: u32) -> Option<String>
- Scope: `impl GraphwarFunctionData`

```rust
/// 对应原版 `GraphwarFunctionData::get_corrected_function_text`。
```

### `L241` — fn get_function_points(&self, owner_id: u32) -> Option<&[(f64, f64)]>
- Scope: `impl GraphwarFunctionData`

```rust
/// 对应原版 `GraphwarFunctionData::get_function_points`。
```

### `L248` — fn get_function_active_tick(&self, owner_id: u32) -> Option<u32>
- Scope: `impl GraphwarFunctionData`

```rust
/// 对应原版 `GraphwarFunctionData::get_function_active_tick`。
```

### `L253` — fn get_function_update_tick(&self, owner_id: u32) -> Option<u32>
- Scope: `impl GraphwarFunctionData`

```rust
/// 对应原版 `GraphwarFunctionData::get_function_update_tick`。
```

### `L258–L259` — fn get_function_fade_on_tick(&self, owner_id: u32, tick: u32) -> f64
- Scope: `impl GraphwarFunctionData`

```rust
/// 对应原版 `GraphwarFunctionData::get_function_fade_on_tick`：
/// 仅当 `active_tick` 与 `points` 均已设置时按揭示+淡出算式返回 alpha，否则返回 `1.0`。
```

### `L270–L271` — fn get_active_functions_on_tick(&self, tick: u32) -> Vec<u32>
- Scope: `impl GraphwarFunctionData`

```rust
/// 按原版双 `Option` 守卫（`active_tick.is_some()` 且 `points.is_some()`）收集当前活跃函数 id。
/// 0x3be619 和后续收集循环按桶遍历顺序追加，跨随机种子只比较集合。
```

### `L284` — fn get_active_functions_on_tick_no_fade(&self, tick: u32) -> Vec<u32>
- Scope: `impl GraphwarFunctionData`

```rust
/// 按原版双 `Option` 守卫收集仍在揭示期内（不含淡出尾巴）的活跃函数 id。
```

### `L298–L300` — struct GraphwarFunctionManager

```rust
/// 原版 `GraphwarFunctionManager` —— **32 字节 / 4 个 8 字节字段**（`观测`）。
///
/// 字段偏移来自三份构建（arm64 / x86 Linux / Windows DLL）。构造路径见 §三。
```

### `L303` — `struct GraphwarFunctionManager`

```rust
/// `+0x00`：指向**自己**的弱句柄（`Rc::new_cyclic` 给的那个 `Weak` 的克隆）。
```

### `L305` — `struct GraphwarFunctionManager`

```rust
/// `+0x08`：事件队列（`set_function` / `set_function_active_tick` 用它 `add_event`）。
```

### `L307` — `struct GraphwarFunctionManager`

```rust
/// `+0x10`：容器弱句柄（`set_function` 用它 `get_module_wk::<GraphwarTickHandler>()`）。
```

### `L309` — `struct GraphwarFunctionManager`

```rust
/// `+0x18`：`Arc<Mutex<…>>` —— 7 个方法都先拿这把锁。
```

### `L313` — const _: () = assert!(std::mem::size_of::<GraphwarFunctionManager>() == 32)

```rust
/// 编译期硬闸：原版 `GraphwarFunctionManager` 是 **32 字节**。
```

### `L315` — const _: () = assert!(std::mem::size_of::<GraphwarFunctionData>() == 48)

```rust
/// 编译期硬闸：内层 `GraphwarFunctionData` 是 **48 字节**（= 一张 `HashMap`）。
```

### `L317` — const _: () = assert!(std::mem::size_of::<FunctionState>() == 112)

```rust
/// 编译期硬闸：`FunctionState` 值宽 **112 字节**（见 §四）。
```

### `L320–L322`

```rust
// ---------------------------------------------------------------------------
// 六、活跃窗口 / 淡出（T88；纯函数，逐条翻自 x86 指令，见文件头 §六）
// ---------------------------------------------------------------------------
```

### `L324–L325` — const REVEAL_POINTS_PER_TICK: u32 = 30

```rust
/// 每 tick 揭示几个点（`0x3be601`–`0x3be608` 的 `30·d`；同一常量在
/// `GraphwarPlane::draw` 的喂点循环 `0x4b67a0`–`0x4b6812` 里也是 30）。
```

### `L328–L331` — const ACTIVE_TAIL_POINTS: u64 = 1800

```rust
/// 揭示完之后还能在场的"尾巴"（`0x3be60b` 的 `add $0x708,%edi` = **1800** 点）。
///
/// `1800 / 30 = 60` tick —— 与 [`function_fade_on_tick`] 的分母 `60` 是同一个数
/// （淡出窗口 1 s @ 60 Hz）。
```

### `L334–L342` — fn is_active_on_tick(tick: u32, active_tick: u32, points_len: usize) -> bool

```rust
/// 一条函数在本 tick **还在场**（`get_active_functions_on_tick` `0x456df0` 的谓词，
/// 真身在 `0x3be540`；见文件头 §六的指令表）。
///
/// ```text
/// tick > active_tick（**严格**） ∧ 30·(tick-active_tick) < points.len() + 1800
/// ```
///
/// 调用方先检查 `active_tick` 与 `points` 均为 Some（桶 +0x70 与 +0x50）。
/// 乘法与加法在 u32 内回绕。
```

### `L344` — `fn is_active_on_tick(tick: u32, active_tick: u32, points_len: usize) -> bool`

```rust
// 0x3be5fb：`jbe skip` —— tick <= active_tick ⇒ 不在场
```

### `L348` — `fn is_active_on_tick(tick: u32, active_tick: u32, points_len: usize) -> bool`

```rust
// 0x3be601–0x3be611：30·d 与 len+1800 的**无符号**比较
```

### `L353–L356` — fn is_active_on_tick_no_fade(tick: u32, active_tick: u32, points_len: usize) -> bool

```rust
/// `get_active_functions_on_tick_no_fade`（**`0x456f80`**，真身在 `0x3bf620`）的谓词：
/// 同样的三条前置，末项是 `30·d < points.len()`（**没有** `+1800` 的尾巴）。
///
/// 用它问"这条函数**还在揭示**吗"（而不是"还在出生窗口里吗"）。
```

### `L361` — `fn is_active_on_tick_no_fade(tick: u32, active_tick: u32, points_len: usize) -> bool`

```rust
// 0x3bf6e1..0x3bf6ed 同样在 edx 和 edi 之间做 32 位比较。
```

### `L365–L368` — fn active_window_ticks(points_len: usize) -> u64

```rust
/// 在 32 位乘加均未回绕的正常揭示窗口内，返回还在场的最大 `d = tick − active_tick`。
///
/// 由 [`is_active_on_tick`] 直接解出来：`30·d < len+1800` ⇔ `d ≤ ⌊(len+1799)/30⌋`。
/// `len = 0`（已设置空点列）⇒ **59**；`len = 780` ⇒ **85**。
```

### `L374–L386` — fn function_fade_on_tick(tick: u32, active_tick: u32, points_len: usize) -> f64

```rust
/// 原版 `GraphwarFunctionData::get_function_fade_on_tick`（x86 **`0x455a40`**）的算式。
///
/// 返回这一帧该给的 **alpha**：
///
/// * 未到场 / 还在揭示（`d <= len/30`） ⇒ **`1.0`**；
/// * 揭示完之后线性淡出：`alpha = max(0.0, 1.0 − (d − len/30)/60)`；
/// * 窗口外（`d ≥ len/30 + 60`）⇒ 被 `max(...,0.0)` 夹到 **`0.0`**
///   （离场时机另由活跃谓词决定）。
///
/// 调用点：`GraphwarPlane::draw` 的喂点循环尾部
/// `0x4b69fe call [0x9bbd08]` → `0x455a40`，结果直接进 `FunctionDrawer::update_function_fade`
/// （`0x4b6a0e`）。**此前文档把这条记为"没有 x86 落点"**：那是只看 `call rel32` 的结论；
/// 槽 `0x9bbd08` 的 `.rela.dyn` addend 就是 `0x455a40`（`tools/addr_probe.py callers` 可复算）。
```

### `L388` — `fn function_fade_on_tick(tick: u32, active_tick: u32, points_len: usize) -> f64`

```rust
// 0x455b0a：`sub %ecx,%ebx` / `jbe default`（d <= 0 ⇒ 1.0）
```

### `L392` — `fn function_fade_on_tick(tick: u32, active_tick: u32, points_len: usize) -> f64`

```rust
// 0x455b0f–0x455b1e：`len`（截成 u32）无符号除 30（magic 0x88888889 >> 36）
```

### `L394` — `fn function_fade_on_tick(tick: u32, active_tick: u32, points_len: usize) -> f64`

```rust
// 0x455b22：`sub %ecx,%ebx` / `jbe default`（还在揭示 ⇒ 1.0）
```

### `L398` — `fn function_fade_on_tick(tick: u32, active_tick: u32, points_len: usize) -> f64`

```rust
// 0x455b2e–0x455b42：`d2 / (-60.0) + 1.0` 再 `max(…, 0.0)`
```

### `L403` — const SIZE: usize = std::mem::size_of::<GraphwarFunctionManager>()
- Scope: `impl GraphwarFunctionManager`

```rust
/// 原版尺寸（32 B），给 `root_wiring` 的台账用。
```

### `L406` — fn new(
- Scope: `impl GraphwarFunctionManager`

```rust
/// 对应原版 `GraphwarFunctionManager::new`（经 `Rc::new_cyclic` 构造弱自句柄）。
```

### `L421–L424` — fn skeleton() -> Self
- Scope: `impl GraphwarFunctionManager`

```rust
/// 造一个**空壳**实例：字段类型与顺序照原版，内容全是"空"。
///
/// 这不是原版的 `new`（原版 `new` 要一个真事件队列 + 真容器弱句柄，见本文件 §三）；
/// 它只让 `root_wiring` 的容器里有**真布局的对象**可取回。
```

### `L434–L435` — fn data_mutex_ptr(&self) -> *const Mutex<GraphwarFunctionData>
- Scope: `impl GraphwarFunctionManager`

```rust
/// 原版 7 个方法都先拿的那把锁（`Arc<Mutex<GraphwarFunctionData>>`）的地址。
/// 给验收做只读探针（原版没有这个方法，它只是"布局确实被那个字段占着"的把手）。
```

### `L440–L444` — fn set_function(
- Scope: `impl GraphwarFunctionManager`

```rust
/// 对应原版 `GraphwarFunctionManager::set_function`：
/// 1. 从容器中的 `GraphwarTickHandler` 读取当前 `current_tick`（`0x455e66` 失败则跳至 `0x4563f6` panic）；
/// 2. 解析 `corrected_function.unwrap_or("")` 为前缀 token 序列；
/// 3. 写入完整 [`FunctionState`]（`points = None`、`active_tick = None`、`update_tick = Some(tick)`）；
/// 4. 向共享 `event_queue` 推入完整载荷的 `GraphwarEvent::FunctionInfo`。
```

### `L463` — `impl GraphwarFunctionManager > fn set_function(`

```rust
// 0x4561db 写表，0x45638f 在持锁期间入队，0x4563c8 解锁。
```

### `L475` — fn get_function(&self, owner_id: u32) -> Option<MathFunction>
- Scope: `impl GraphwarFunctionManager`

```rust
/// 对应原版 `GraphwarFunctionManager::get_function`。
```

### `L483` — fn get_function_text(&self, owner_id: u32) -> Option<String>
- Scope: `impl GraphwarFunctionManager`

```rust
/// 对应原版 `GraphwarFunctionManager::get_function_text`。
```

### `L491` — fn get_corrected_function_text(&self, owner_id: u32) -> Option<String>
- Scope: `impl GraphwarFunctionManager`

```rust
/// 供 `FunctionDrawer` / `PlayScreenControl` 读取修正后的函数文本。
```

### `L499` — fn get_function_points(&self, owner_id: u32) -> Option<Vec<(f64, f64)>>
- Scope: `impl GraphwarFunctionManager`

```rust
/// 供 `FunctionDrawer` 读取已缓存的弹道点列。
```

### `L508` — fn get_function_active_tick(&self, owner_id: u32) -> Option<u32>
- Scope: `impl GraphwarFunctionManager`

```rust
/// 供 `FunctionDrawer` / `PlayScreenControl` 读取激活 tick。
```

### `L516` — fn get_function_update_tick(&self, owner_id: u32) -> Option<u32>
- Scope: `impl GraphwarFunctionManager`

```rust
/// 供 `PlayScreenControl` 读取最近一次 `set_function` 的更新 tick。
```

### `L524–L526` — fn set_function_points(
- Scope: `impl GraphwarFunctionManager`

```rust
/// 对应原版 `GraphwarFunctionManager::set_function_points`：
/// 仅当 `owner_id` 已在表中时更新点列；若新点列为 `Some(pts)` 且非空，向共享
/// `event_queue` 广播 `GraphwarEvent::FunctionPoints`（取首点 `(start_x, start_y)` 与末点 `end_x`）。
```

### `L537` — `impl GraphwarFunctionManager > fn set_function_points(`

```rust
// 0x456983..0x45698f：None 和空列都跳过发布，仍在 0x456a23..2e 替换旧列。
```

### `L553` — fn clear_function_points(&mut self, owner_id: u32)
- Scope: `impl GraphwarFunctionManager`

```rust
/// 清空指定实体的弹道点列（等价于 `set_function_points(owner_id, None)`，不发事件）。
```

### `L558–L560` — fn set_function_active_tick(&mut self, owner_id: u32, active_tick: Option<u32>)
- Scope: `impl GraphwarFunctionManager`

```rust
/// 对应原版 `GraphwarFunctionManager::set_function_active_tick`：
/// 仅当 `owner_id` 已在表中时写入 `active_tick`；仅当为 `Some(tick)` 时向共享
/// `event_queue` 广播 `GraphwarEvent::FunctionActive`。
```

### `L566` — `impl GraphwarFunctionManager > fn set_function_active_tick(&mut self, owner_id: u32, active_tick: Option<u32>)`

```rust
// 0x456c9c..0x456ca8 先写 Option，再判 Some，0x456ce1 持锁入队。
```

### `L578` — fn get_active_functions_on_tick(&self, tick: u32) -> Vec<u32>
- Scope: `impl GraphwarFunctionManager`

```rust
/// 对应原版 `GraphwarFunctionManager::get_active_functions_on_tick`。
```

### `L586` — fn get_active_functions_on_tick_no_fade(&self, tick: u32) -> Vec<u32>
- Scope: `impl GraphwarFunctionManager`

```rust
/// 对应原版 `GraphwarFunctionManager::get_active_functions_on_tick_no_fade`。
```

### `L594` — fn get_function_fade_on_tick(&self, owner_id: u32, tick: u32) -> f64
- Scope: `impl GraphwarFunctionManager`

```rust
/// 读取指定实体在指定 tick 的淡出透明度。
```

### `L602` — fn clear_functions(&mut self)
- Scope: `impl GraphwarFunctionManager`

```rust
/// 清空全部已缓存的函数状态。
```

### `L610` — fn all_owner_ids(&self) -> Vec<u32>
- Scope: `impl GraphwarFunctionManager`

```rust
/// 列出当前已登记函数的全部实体编号（按升序排列）。
```

### `L625–L654`

```rust
// ---------------------------------------------------------------------------
// 七、行为层 `FunctionTable`（T49：从 `_scaffold/root_wiring.rs` 搬回本模块）
// ---------------------------------------------------------------------------
//
// ⚠️ **类型名不是原版的**：原版把行为写成 `GraphwarFunctionManager` 自己的 6 个方法
// （`impl` 就在本文件）。我方历史上写成了 `_scaffold/root_wiring.rs` 里的一张"表"，
// 违反 `AGENTS.md` §4「文件名就是证据」——T36 审计（`docs/06-verification.md` (6-86.4)）把这列为第 ② 处。
//
// 搬过来时**没有原样搬迁**，按指令改了一处最要紧的：
//
// **三个 `set_*` 会发事件**（原先我方 `outbox` 一条都不写，档位因此停在 `layout`）。
// 这条不是我方选择，是原版行为，三处立即数都读到了（**逐位**）：
//
// ```text
// 0x455e30 set_function             0x456377 movabs rax,0x7fffffffffffffff ; 0x456381 add rax,0x24
//                                   ⇒ 0x8000000000000023 = tag 0x23 = 35 FunctionInfo
//                                   ; 载荷 = 原文、可选修正文本、士兵 ID（见 §五）
//                                   ; 0x45638f call [GOT 0x9bac80] -> 0x3d3530 add_event
// 0x456b80 set_function_active_tick  0x456cd3 lea rax,[r9+0x25]  ⇒ tag 0x24 = 36 FunctionActive
//                                   ; 载荷 [rsp+0x18]=id, [rsp+0x1c]=active_tick
// 0x456810 set_function_points       0x4569d3 lea rax,[r8+0x26]  ⇒ tag 0x25 = 37 FunctionPoints
//                                   ; 载荷 = 三个 f64 与士兵 ID（见 §五）
// ```
//
// ⇒ 本层的 `outbox` 现在按这三条推进去（载荷里的字段本层还不建结构，只记 tag 对应的变体，
// 这是**我方形状**的差异，照实登记）。
//
// ⚠️ 档位字符串仍是 `layout`（`root_wiring::slot_status("GraphwarFunctionManager")`）：
// 它被 `client/tools/assemble_check.gd`（`:144` 与 `TIER_TALLY`）钉死，而本任务禁止改
// `client/**` ⇒ **两边要同时改才能升档**，登记在 `docs/06-verification.md` (6-99) 的遗留里。
```

### `L656–L662` — struct FunctionTable

```rust
/// 函数槽表：**我方形状**的行为层，接的是原版 `GraphwarFunctionManager` 的 6 个入口。
///
/// 字段与布局的关系：原版把状态全装在 `+0x18` 那个 `Arc<Mutex<GraphwarFunctionData>>` 里
/// （一张 `HashMap<u32, FunctionState>`，`FunctionState` 112 B 未逐字段解出，见 §六）。
/// 本层把 `FunctionState` 里**已知用途**的三小块拆成三张表：
/// 文本 token（`set_function` / `get_function` / `get_function_text`）、`active_tick`、
/// 终点 `(x, y)`——这是**我方形状**，不是原版字段的逐字节对应。
```

### `L665` — `struct FunctionTable`

```rust
/// `soldier_id → token 序列`（原版一格一士兵，`docs/98` §3.1）。
```

### `L667` — `struct FunctionTable`

```rust
/// 原始函数文本（由 `set_function_with_corrected` 写入）。
```

### `L669` — `struct FunctionTable`

```rust
/// 修正函数文本（由 `set_function_with_corrected` 写入）。
```

### `L671` — `struct FunctionTable`

```rust
/// `set_function_active_tick` 写进去的那个 tick。
```

### `L673` — `struct FunctionTable`

```rust
/// `set_function_points` 写进去的终点（`FunctionPoints.end_x/end_y`）。
```

### `L675` — `struct FunctionTable`

```rust
/// 完整点列缓存（由 `set_function_points_vec` 写入）。
```

### `L677–L681` — `struct FunctionTable`

```rust
/// `set_function_points` 那条点序列的**长度**（原版 `bucket+0x60` 的 `Vec` len）。
///
/// 活跃窗口的两条判据都要它（`30·d < len + 1800` / `30·d < len`，见 §八），
/// 而本层只存终点 ⇒ 由调用方（`GraphwarPlane` 注点时）把长度一并报进来。
/// **T88 新增**：在这之前本层按 `len = 0` 算，窗口退化成恒 60 tick（那是错的）。
```

### `L683–L684` — `struct FunctionTable`

```rust
/// 订阅名（**恒空 = 原版这一型也不订阅**，这是正面证据：构造体内无
/// `EventHandler::subscribe`，见模板文档 §三）。
```

### `L686` — `struct FunctionTable`

```rust
/// 发件箱：三个 `set_*` 按原版各发一条（tag 35 / 36 / 37，见 §七 的指令表）。
```

### `L707–L709` — fn new() -> Self
- Scope: `impl FunctionTable`

```rust
/// 原版 `GraphwarFunctionManager::new`（**内联**，x86 `0x5236e0` / arm64 `0x419c80`）。
///
/// 原版 `new` 要一条真事件队列 + 容器弱句柄（`Rc::new_cyclic`）；本层只造空表（差异照实登记）。
```

### `L711` — `impl FunctionTable > fn new() -> Self`

```rust
// 0x5236e0 — 原版构造体内联在 Rc::new_cyclic_in；本层给空表
```

### `L715–L719` — fn set_function(&mut self, soldier_id: u32, tokens: Vec<Token>)
- Scope: `impl FunctionTable`

```rust
/// 原版 `set_function`（x86 **`0x455e30`**）：写一格 + **发 `FunctionInfo`(35)**。
///
/// tag 证据：`0x456377 movabs 0x7fff…ffff` → `0x456381 add rax,0x24` ⇒ `0x8000…0023` = 35；
/// 投递：`0x45638f call [GOT 0x9bac80]` → `0x3d3530 GraphwarEventQueue::add_event`。
/// 完整载荷见 §五。该装配探针只记 tag。
```

### `L721` — `impl FunctionTable > fn set_function(&mut self, soldier_id: u32, tokens: Vec<Token>)`

```rust
// 0x455e30 — 写表后 add_event(tag 35 FunctionInfo)
```

### `L728` — fn set_function_with_corrected(
- Scope: `impl FunctionTable`

```rust
/// 对齐原版三参签名 `set_function(owner_id, function, corrected_function)` 的行为层入口。
```

### `L750` — fn get_function(&self, soldier_id: u32) -> Option<&[Token]>
- Scope: `impl FunctionTable`

```rust
/// 原版 `get_function`（x86 **`0x455b60`**）：读一格（函数体首句读 `self+0x18` 那把锁）。
```

### `L752` — `impl FunctionTable > fn get_function(&self, soldier_id: u32) -> Option<&[Token]>`

```rust
// 0x455b60 — 读 self+0x18 的 HashMap 里的一格
```

### `L756–L758` — fn get_function_text(&self, soldier_id: u32) -> Option<String>
- Scope: `impl FunctionTable`

```rust
/// 原版 `get_function_text`（x86 **`0x4565f0`**）：那一格的文本。
///
/// 文本生成本身走 `math_function::to_text`（`docs/119` 1032/1032 对拍）。
```

### `L760` — `impl FunctionTable > fn get_function_text(&self, soldier_id: u32) -> Option<String>`

```rust
// 0x4565f0 — 取那一格再吐文本（Location :169:26）
```

### `L767` — fn get_corrected_function_text(&self, soldier_id: u32) -> Option<&str>
- Scope: `impl FunctionTable`

```rust
/// 读取由 `set_function_with_corrected` 写入的修正函数文本。
```

### `L772–L775` — fn set_function_active_tick(&mut self, soldier_id: u32, tick: u32)
- Scope: `impl FunctionTable`

```rust
/// 原版 `set_function_active_tick`（x86 **`0x456b80`**）：记在场起始 tick + **发 `FunctionActive`(36)**。
///
/// tag 证据：`0x456cd3 lea rax,[r9+0x25]`（`r9 = 0x7fff…ffff`）⇒ `0x8000…0024` = 36；
/// 载荷 `[rsp+0x18]=id`、`[rsp+0x1c]=active_tick`；投递 `0x456ce1`。
```

### `L777` — `impl FunctionTable > fn set_function_active_tick(&mut self, soldier_id: u32, tick: u32)`

```rust
// 0x456b80 — 写 active_tick 后 add_event(tag 36 FunctionActive)
```

### `L782` — fn set_function_active_tick_opt(&mut self, soldier_id: u32, tick: Option<u32>)
- Scope: `impl FunctionTable`

```rust
/// 支持 `Option<u32>` 语义的 `set_function_active_tick`：`Some(t)` 写入并广播，`None` 清除且不广播。
```

### `L795` — fn active_tick_of(&self, soldier_id: u32) -> Option<u32>
- Scope: `impl FunctionTable`

```rust
/// 读回 `active_tick`（原版没有单独的 getter，`get_active_functions_on_tick` 内联读它）。
```

### `L800–L806` — fn set_function_points(&mut self, soldier_id: u32, x: f64, y: f64)
- Scope: `impl FunctionTable`

```rust
/// 原版 `set_function_points`（x86 **`0x456810`**）：记终点 + **发 `FunctionPoints`(37)**。
///
/// tag 证据：`0x4569d3 lea rax,[r8+0x26]`（`r8 = 0x7fff…ffff`）⇒ `0x8000…0025` = 37；
/// 载荷 `xmm` 两个 f64 + `[rsp+0x30]` 的 id；投递 `0x4569e1`。
///
/// 第三个实参在原版是**整条点序列**（`Vec<(f64,f64)>`，16 B/点，见 `0x4569a2`–`0x4569ce`
/// 里那段"取首点 + 取末点 x"的载荷拼装），本层只留终点 + 长度两样东西。
```

### `L808` — `impl FunctionTable > fn set_function_points(&mut self, soldier_id: u32, x: f64, y: f64)`

```rust
// 0x456810 — 写终点后 add_event(tag 37 FunctionPoints)
```

### `L813` — fn set_function_points_vec(&mut self, soldier_id: u32, points: Vec<(f64, f64)>)
- Scope: `impl FunctionTable`

```rust
/// 写入整条采样点序列（同步更新点列长度与终点，非空时发 `FunctionPoints`）。
```

### `L825` — fn get_function_points(&self, soldier_id: u32) -> Option<&[(f64, f64)]>
- Scope: `impl FunctionTable`

```rust
/// 读回由 `set_function_points_vec` 写入的完整点序列。
```

### `L830–L833` — fn set_function_points_len(&mut self, soldier_id: u32, len: usize)
- Scope: `impl FunctionTable`

```rust
/// 把点序列的**长度**一并报进来（原版那一步就是 `set_function_points` 的
/// `Vec` len；本层拆成两个入口是因为我们只存终点）。
///
/// 活跃窗口的两条判据都要它（见 §八），不报就按 `len = 0` 算（窗口恰好 60 tick）。
```

### `L838` — fn points_len_of(&self, soldier_id: u32) -> usize
- Scope: `impl FunctionTable`

```rust
/// 读回点序列长度（原版没有单独的 getter，两个 `get_active_*` 内联读 `bucket+0x60`）。
```

### `L843` — fn points_of(&self, soldier_id: u32) -> Option<(f64, f64)>
- Scope: `impl FunctionTable`

```rust
/// 读回终点（原版没有单独的 getter）。
```

### `L848–L854` — fn get_active_functions_on_tick(&self, tick: u32) -> Vec<u32>
- Scope: `impl FunctionTable`

```rust
/// 原版 `get_active_functions_on_tick`（x86 **`0x456df0`**）：本 tick 还在场的那些 id。
///
/// 判据 = [`is_active_on_tick`]（`tick > active_tick` **严格**，且
/// `30·(tick−active_tick) < points.len() + 1800`），逐条翻自 `0x3be5e6`–`0x3be613`。
///
/// **T88 更正**：此前这里按 `points.len() = 0` 算（窗口恒 60 tick），因为本层当时
/// 不知道点序列有多长；现在由 [`FunctionTable::set_function_points_len`] 报进来。
```

### `L866–L867` — fn get_active_functions_on_tick_no_fade(&self, tick: u32) -> Vec<u32>
- Scope: `impl FunctionTable`

```rust
/// 原版 `get_active_functions_on_tick_no_fade`（x86 **`0x456f80`**）：只问"还在揭示吗"
/// （末项没有 `+1800` 的尾巴，见 [`is_active_on_tick_no_fade`]）。
```

### `L879–L882` — fn get_function_fade_on_tick(&self, soldier_id: u32, tick: u32) -> f64
- Scope: `impl FunctionTable`

```rust
/// 原版 `get_function_fade_on_tick`（x86 **`0x455a40`**）：这一帧该给的 alpha。
///
/// 表里没有这一格（或还没 `set_function_active_tick` / `set_function_points`）
/// ⇒ **`1.0`**（原版那三条 `default` 臂都是 `movsd 0x19f570` = 1.0）。
```

### `L890` — fn len(&self) -> usize
- Scope: `impl FunctionTable`

```rust
/// 槽数（原版没有；验收用）。
```

### `L895` — fn is_empty(&self) -> bool
- Scope: `impl FunctionTable`

```rust
/// 槽是否空（原版没有；验收用）。
```

### `L900` — fn take_outbox(&mut self) -> Vec<Event>
- Scope: `impl FunctionTable`

```rust
/// 取走发件箱（三个 `set_*` 各推进去一条，见 §七）。
```

### `L905` — fn outbox_len(&self) -> usize
- Scope: `impl FunctionTable`

```rust
/// 发件箱里有几条。
```

### `L922` — fn layout_matches_the_original_32_bytes()
- Scope: `mod tests`

```rust
/// 4 个字段偏移 + 总尺寸 == 原版（`观测`，三份构建逐偏移一致，见文件头表格）。
```

### `L940` — fn inner_data_is_one_hashmap_of_48_bytes()
- Scope: `mod tests`

```rust
/// 内层 48 字节 = 一张 `HashMap<u32, FunctionState>`（`观测`）。
```

### `L956` — fn skeleton_has_the_four_empty_fields()
- Scope: `mod tests`

```rust
/// 空壳实例的四个字段都是"空"值（不 panic、可取回）。
```

### `L967` — `mod tests`

```rust
// ── §六：活跃窗口 / 淡出（T88；期望值全部来自反汇编，不来自本实现）──────────────
```

### `L969–L970` — fn active_window_is_strict_and_has_an_1800_point_tail()
- Scope: `mod tests`

```rust
/// `get_active_functions_on_tick`（`0x3be5e6`–`0x3be613`）：
/// `tick > active_tick` **严格**，且 `30·d < len + 1800`。
```

### `L973` — `mod tests > fn active_window_is_strict_and_has_an_1800_point_tail()`

```rust
// 严格大于：tick == active_tick 不在场（0x3be5fb 的 `jbe`）
```

### `L977` — `mod tests > fn active_window_is_strict_and_has_an_1800_point_tail()`

```rust
// 0 点（还没注入）⇒ 尾巴 1800/30 = 60 tick：d=59 ⇒ 30·59 = 1770 < 1800 还在场
```

### `L982` — `mod tests > fn active_window_is_strict_and_has_an_1800_point_tail()`

```rust
// 780 点 = 26 tick 揭示完 ⇒ d ≤ 85（30·85 = 2550 < 2580）
```

### `L988` — fn no_fade_variant_stops_as_soon_as_reveal_completes()
- Scope: `mod tests`

```rust
/// `get_active_functions_on_tick_no_fade`（`0x3bf620`）：末项 `30·d < len`，**没有**尾巴。
```

### `L996–L997` — fn fade_is_one_until_reveal_ends_then_linear_over_60_ticks()
- Scope: `mod tests`

```rust
/// `get_function_fade_on_tick`（`0x455a40`）：未在场 / 还在揭示 ⇒ **1.0**；
/// 之后 `max(0, 1 − (d − len/30)/60)`。
```

### `L1000` — `mod tests > fn fade_is_one_until_reveal_ends_then_linear_over_60_ticks()`

```rust
// len = 780 ⇒ len/30 = 26（magic 除法，无符号）
```

### `L1004` — `mod tests > fn fade_is_one_until_reveal_ends_then_linear_over_60_ticks()`

```rust
// d = 27 ⇒ d2 = 1 ⇒ 1 − 1/60
```

### `L1006` — `mod tests > fn fade_is_one_until_reveal_ends_then_linear_over_60_ticks()`

```rust
// d = 86 ⇒ d2 = 60 ⇒ 恰好 0.0
```

### `L1008` — `mod tests > fn fade_is_one_until_reveal_ends_then_linear_over_60_ticks()`

```rust
// 再往后被 max(…, 0.0) 夹住（0x455b42 的 `maxsd`）
```

### `L1010` — `mod tests > fn fade_is_one_until_reveal_ends_then_linear_over_60_ticks()`

```rust
// len = 0 ⇒ len/30 = 0 ⇒ d=1 就开始淡出（第 1 tick 后 alpha = 1−1/60）
```

### `L1012` — `mod tests > fn fade_is_one_until_reveal_ends_then_linear_over_60_ticks()`

```rust
// 0x455a4c：HashMap 空/没这一格 ⇒ 1.0（本层由 `get_function_fade_on_tick` 兜）
```

### `L1017–L1018` — fn table_window_uses_the_reported_point_count()
- Scope: `mod tests`

```rust
/// `FunctionTable` 的三张表接线：`active_tick` + `points_len` 一起决定窗口，
/// 淡出走同一份算式（这张表是**我方形状**，原版状态在 `FunctionState` 里）。
```

### `L1023` — `mod tests > fn table_window_uses_the_reported_point_count()`

```rust
// 没报长度 ⇒ 尾巴 1800/30 = 60 tick（d ≤ 59）
```

### `L1028` — `mod tests > fn table_window_uses_the_reported_point_count()`

```rust
// 报 780 点 ⇒ d ≤ 85
```

### `L1032` — `mod tests > fn table_window_uses_the_reported_point_count()`

```rust
// no_fade：揭完即退（26 tick）
```

### `L1035` — `mod tests > fn table_window_uses_the_reported_point_count()`

```rust
// 淡出在表上也能读
```
