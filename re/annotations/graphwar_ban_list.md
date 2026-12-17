# Reverse-Engineering Annotations: `src/graphwar_ban_list.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_ban_list.rs`)
- **Current location**: `src/graphwar_ban_list.rs`
- **Migrated comment lines**: 110 full-line comments (60 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L88`

```rust
//! `graphwar_ban_list`：封禁表 `GraphwarBanList`（原版模块，**96 字节、2 个方法**）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律 **arm64 vaddr**（未 strip 的 Android 2.0.60 `.symtab`，符号名就是源码名）。
//!
//! Linux 的接入和封禁表写入点分别为 0x45b1a0 和 0x45af72。
//! Android 的独立函数符号补上了构造和只读查询边界。
//!
//! ## 1. 函数清单（Android 侧**只有 2 个**，都没进过 527 分母）
//!
//! | 函数 | arm64 vaddr / 字节 | 源码行 | 职责 | 档位 |
//! |---|---|---|---|---|
//! | `new` | `0x4086a0` / 348 | — | 建两张空哈希表（各调一次 `RandomState::new` 的 thread-local） | **观测** |
//! | `is_connection_banned` | `0x408460` / 576 | — | `u32` 连接号 → 是否封禁 | **观测** |
//!
//! 两个函数的地址范围都恰好接到下一个符号（`0x408460 + 0x240 = 0x4086a0`、
//! `0x4086a0 + 0x15c = 0x4087fc` 之后是 `brk`/`_Unwind_Resume` 收尾），**无重叠符号**。
//!
//! ## 2. 结构体形状（96 字节 = 2 × 48，**观测** + 1 处**推断**）
//!
//! `is_connection_banned` 里两次 hashbrown 查表用的是**两套独立字段**（偏移全部直读）：
//!
//! | 表 | ctrl | bucket_mask | `items`（空判） | hasher | 跨度 |
//! |---|---|---|---|---|---|
//! | 表 A（先建，`+0x00`） | `+0x00` | `+0x08` | **`+0x18`** | `+0x20` | `0x00..0x30` |
//! | 表 B（`+0x30`） | `+0x30` | `+0x38` | **`+0x48`** | `+0x50` | `0x30..0x60` |
//!
//! 两个表各 48 字节（`ctrl 8 + mask 8 + growth_left 8 + items 8 + RandomState 16`）
//! ⇒ `0x60 = 96`，与 `graphwar_module_container::MODULES` 里登记
//! `GraphwarBanList` 的 `size: 96`（模块容器的 vtable `size` 字）**逐值相符** ——
//! 这是两条独立证据的交叉验证，不是循环论证（一条来自本函数指令，一条来自
//! 注册表 vtable，见 `src/graphwar_module_container.rs`）。
//!
//! `new`（`0x408760 alloc(0x78, 8)`）分配的**不是** 96 而是 **120 = 0x78** 字节：
//! `RcInner<RefCell<GraphwarBanList>>` = `strong 8 + weak 8 + RefCell borrow 8 + value 96`。
//! 独立的符号证据：`0x4087f0 bl drop_in_place<RcInner<RefCell<GraphwarBanList>>>`
//! （符号名 `0x416c64`）与 `0x41c3c0 Rc::drop_slow`。⇒ 原版 `new` 的返回类型是
//! **`Rc<RefCell<GraphwarBanList>>`**（**观测**），不是裸 `Self`。
//!
//! ## 3. `is_connection_banned` 的语义（**观测**，逐条指令）
//!
//! ```text
//! 0x408470  ldr x8,[x0,#0x48]; cbz x8 → 0x408678(mov w0,wzr)   ; 表 B 空 ⇒ false
//! 0x408484  add x0,x0,#0x50 / hash_one(&connection: u32)        ; 用表 B 的 hasher
//! 0x4084a4  ldp x10,x9,[x19,#0x30] → ctrl/mask；探测循环        ; hashbrown find
//! 0x4084d8  ldur w14,[x21,#-0x18]; cmp w20,w14；不等则继续探测  ; 键 = 4 字节 u32
//! 0x408524  ldr x8,[x19,#0x18]; cbz x8 → 0x408678               ; 表 A 空 ⇒ false
//! 0x40852c  add x0,x0,#0x20 / hash_one(取到的那条 value)         ; 用表 A 的 hasher
//! 0x408538  ldp x10,x9,[x19] → ctrl/mask；探测循环              ; 表 A find（键 = 同一个 value）
//! 0x40868c  mov w0,#1                                            ; 两表都命中 ⇒ true
//! ```
//!
//! ⇒ `is_connection_banned(c) = 表B[c] 存在 ∧ 表A[表B[c]] 存在`（**观测**）。
//! 表 A 的元素类型与表 B 的 value 是**同一个类型**（同一块字节被两次 hash/比较）。
//!
//! ### 3.1 地址族和载荷（观测）
//!
//! 表 B 的元素步长 **24 = 0x18**（`0x40849c mov w11,#0x18` + `mneg x14,x14,x11`），
//! 键 u32(4) + IP(17) + 尾部对齐(3)。value 的判别位在 **value+0 的最低位**
//! （`0x408548 ldurb w8,[x21,#-0x14]` + `0x40854c tbz w8,#0x0`）：
//!
//! | 变体（按判别位） | 载荷 | 读它的指令 |
//! |---|---|---|
//! | LSB = 0 | `u32` @ value+1 | `0x4085e8 ldur w11,[x21,#-0x13]` |
//! | LSB = 1 | `(u64, u64)` @ value+1 / value+9 | `0x408554` / `0x408550` |
//!
//! 〔观测〕Linux `0x45b13f..0x45b1a0` 在接受连接时把对端地址的族和 4 / 16 字节
//! 写入表 B。`tools/server_connection_oracle.py` 的 `address` 用例以不同端口和同一 IP
//! 验证比较只取地址。复原侧使用 `std::net::IpAddr`，不对 IPv4 映射地址额外归一化。
//!
//! ## 4. 调用者与它造成的**可见行为**（**观测**，这条比函数本身有用）
//!
//! `is_connection_banned` 全 `.text` 里只有 **1 个 `bl` 调用点**：
//! `0x3e5948`，在 `GraphwarRemoteEventHandler::handle_client_remote_event`（`0x3e3ad0`）里。
//! 它拿到 `RcInner` 指针后 `add x0,x0,#0x18`（= value 起点，与 §2 的 RcInner 布局一致）、
//! `+0x10` 递增/递减（= `RefCell::borrow` / `borrow` 结束），然后：
//!
//! * **返回 true** ⇒ `0x3e5960` 起 `alloc(0x15, 1)` 并逐字节拷 `.rodata 0x19bff0` 起的
//!   **21 字节 = `"You have been kicked."`**，再 `0x3e59b8 bl GraphwarEventQueue::add_event`
//!   ⇒ **封禁的效果 = 往事件队列里塞一条 "You have been kicked."**；
//! * 返回 false ⇒ `0x3e5a3c` 继续正常处理该客户端事件。
//!
//! ## 5. 两表的生存期
//!
//! 〔观测〕Linux `0x45ad30` 分别查玩家和房主的连接号，地址存在且与房主地址不同
//! 才向表 A 插入。断线 `0x45a9e1` 只从表 B 移除连接。清理 `0x45a6fd` 只清表 A。
//! 表 A 的桶宽为 17 B，表 B 为 24 B。〔推断〕前者按 `HashSet<IpAddr>` 表达，
//! 从指令不能区分它和 `HashMap<IpAddr, ()>`。
```

## Item & Inline Reverse-Engineering Comments

### `L92–L95` — const SIZE: usize = 96

```rust
/// `size_of::<GraphwarBanList>()`：**96**。
///
/// 档位：**观测** —— 本模块 `is_connection_banned` 的字段偏移（§2 表）算出 `0x60`，
/// 且与 `graphwar_module_container::MODULES` 里 `GraphwarBanList { size: 96 }` 一字不差。
```

### `L98–L101` — const RC_INNER_SIZE: usize = 0x78

```rust
/// `new` 真正分配的那块内存：`RcInner<RefCell<GraphwarBanList>>` = **120 字节**。
///
/// 档位：**观测**（`0x408760 mov w0,#0x78` + `0x408764 mov w1,#8` + `bl __rust_alloc`；
/// 收尾 `0x4087f0 bl drop_in_place<RcInner<RefCell<GraphwarBanList>>>`）。
```

### `L104` — type BanTarget = std::net::IpAddr

```rust
/// 兼容既有类型名，Linux `0x45b13f` 的两条分支分别取 IPv4 或 IPv6。
```

### `L110` — `struct GraphwarBanList`

```rust
/// 表 A（`+0x00`）：被"登记"的那些值本身。
```

### `L112` — `struct GraphwarBanList`

```rust
/// 表 B（`+0x30`）：连接号 → 它对应的那个值。
```

### `L117–L119` — fn new() -> std::rc::Rc<std::cell::RefCell<Self>>
- Scope: `impl GraphwarBanList`

```rust
/// `GraphwarBanList::new`（arm64 **`0x4086a0`** / 348 B）。
///
/// 原版 0x408760 为两张表和引用、借用计数分配 120 B。
```

### `L124–L131` — fn is_connection_banned(&self, connection: u32) -> bool
- Scope: `impl GraphwarBanList`

```rust
/// `GraphwarBanList::is_connection_banned`（arm64 **`0x408460`** / **576** B）：
/// 这个连接号是否被封。
///
/// 三条提前返回的**空判**是原版逐条可读的（顺序不能换）：
/// 1. `0x408470 ldr x8,[x0,#0x48]; cbz x8 ⇒ false` —— 表 B 的 `items == 0`；
/// 2. 表 B 里查不到这个 `u32` ⇒ `false`（`0x4084f0` 那组 ctrl 全 `0xffff…` ⇒ 未命中）；
/// 3. `0x408524 ldr x8,[x19,#0x18]; cbz x8 ⇒ false` —— 表 A 的 `items == 0`；
/// 4. 表 A 命中 ⇒ `0x40868c mov w0,#1`（`true`），否则 `false`。
```
