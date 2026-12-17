# Reverse-Engineering Annotations: `src/graphwar_name_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_name_manager.rs`)
- **Current location**: `src/graphwar_name_manager.rs`
- **Migrated comment lines**: 180 full-line comments (95 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L144`

```rust
//! 名字表：`GraphwarNameManager`（`player_id → String` 一张表 + 一条广播）。
//!
//! 本模块回答三件事：**玩家名字存哪**、**`NameInfo`(60) 的载荷到底几个字段**、
//! **改名的入口是谁**（→ 不是本地 setter，是两个远程事件处理器，§4）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律 **vaddr**（Ghidra = vaddr + `0x100000`）。arm64 侧来自未 strip 的
//! 2.0.60 `libgraphwarrust.so` 的 `.symtab`（函数名+长度直接可读）。
//!
//! ## 1. 函数清单（4 个，全部已定位）
//!
//! | 函数 | x86 vaddr / 字节 | arm64 vaddr / 字节 | 源码行 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `new` | `0x519100` / 578 | `0x40af68` / 552 | 34 | 订阅 `new_connection_event` + `entity_removed_event` | 逐位（两个闭包；x86 侧任务 74 复核） |
//! | `set_name` | `0x519350` / 245 | `0x40b190` / 264 | 57 | 写表 + 发 `NameInfo`(60) | 逐位 |
//! | `send_all_info_events` | `0x518f10` / 285 | `0x40ad58` / 284 | 69 | 遍历整表逐条发 (60) | 逐位 |
//! | `handle_entity_removed_event` | `0x519030` / 141 | `0x40ae74` / 152 | 79 | 删一条 | 逐位 |
//!
//! 〔观测〕x86 长度取 `.eh_frame` FDE 的半开区间。arm64 的两个闭包是
//! `0x40af0c` / 48 B（转交事件）及 `0x40af3c` / 44 B（不转交事件）。
//! Linux 按登记顺序是 `0x5190c0 → 0x3d2d10 → 0x518f10`、
//! `0x5190e0 → 0x3d1580 → 0x519030`。两次登记期间借用标志都为 -1，
//! 含隐含弱引用的计数先 3 后 4。两端复跑见 `tools/manager_constructor_oracle.py`。
//!
//! ## 2. 两条订阅（逐位）
//!
//! arm64 `new` 里两次 `subscribe_to_event`，名字都是长度 **20** 的立即数：
//!
//! | 事件名 | 判别值 | 处理函数 | 证据 |
//! |---|---|---|---|
//! | `new_connection_event` | 5 | `send_all_info_events`（闭包 `0x40af3c`） | 逐位 |
//! | `entity_removed_event` | 14 | `handle_entity_removed_event`（闭包 `0x40af0c`） | 逐位 |
//!
//! ## 3. `NameInfo`(60) 的载荷：`String` + `u32`（逐位，两条独立编码互校）
//!
//! arm64 `set_name` 尾段（事件基址 `sp+0x18`）：
//!
//! ```text
//! mov  x9, #0x3c ; movk x9, #0x8000, lsl #48 ; str x9, [sp,#0x18]   ; tag = 60
//! ldr  q0, [x19]        ; 按值传入的 String 的前 16 字节（cap, ptr）
//! stur q0, [sp, #0x20]  ; → 载荷 +0x00 = cap、+0x08 = ptr
//! ldr  x8, [x19, #0x10] ; len
//! str  x8, [sp, #0x30]  ; → 载荷 +0x10 = len
//! str  w20, [sp, #0x38] ; → 载荷 +0x18 = player_id
//! ```
//!
//! ⇒ 载荷 = `{ String @+0x00（cap/ptr/len）, u32 player_id @+0x18 }`，共 **0x20** 字节，
//! 事件槽宽度 0x48，只比较判别值和有效载荷。未使用的尾部和填充字节无固定值。
//!
//! 〔观测〕两端以含额外 17 字节容量的入参执行。事件保留原指针、长度和容量，
//! 表内副本的容量等于长度。重播按该次运行的桶序逐条复制，空名也有 NameInfo。
//!
//! ## 4. 改名的入口：两个远程事件处理器（逐位，负结果）
//!
//! arm64 全量扫 `bl 0x40b190`（`set_name`）只有 **2 个调用点**：
//!
//! | 调用点 | 所在函数 | 角色 |
//! |---|---|---|
//! | `0x3e4f50` | `GraphwarRemoteEventHandler::handle_client_remote_event` | 服务端处理客户端消息 |
//! | `0x3e707c` | `GraphwarRemoteEventHandler::handle_server_remote_event` | 客户端处理服务端消息 |
//!
//! 两处都是先 `ldr w24, [<event>+0x20]`（= 载荷里的 `player_id`）再 clone 载荷里的
//! `String`，然后 `set_name(player_id, name)`。⇒ **`name_manager` 自己没有任何本地
//! setter 调用者**：名字只从远端进来，本模块只负责"存 + 广播"。
//!
//! 与两个名字事件的关系（`docs/07` §7.2.1 已把判别值定死）：
//!
//! * **59 `name_request_event`** = **写入方向**的载体。全 `.text` 只有两处构造：
//!   `local_player_manager::handle_player_info`（本机玩家首次拿到 `player_id` 时，
//!   见 `graphwar_local_player_manager` §5）与 `computer_player_manager::add_computer_player`
//!   （bot 名）。载荷形状与本模块的 (60) **完全相同**：`{String, u32}`。
//! * **60 `name_info_event`** = **本模块的输出**（`set_name` 一条、`send_all_info_events` 全表）。
//!
//! 〔观测〕Linux 分派见 `fixtures/client_remote_dispatch_truth.jsonl` 的
//! `name_req_owner_ok_long`、`name_req_wrong_owner`、`name_req_unknown_player`。
//! 服务端处理 59 时，只有归属吻合才调用 `0x519350`。客户端处理 60 的调用记录
//! 见 `fixtures/remote_dispatch_truth.jsonl` 的 `NameInfo`，该路径还会发本地 60。
//!
//! ## 5. 与 `graphics_manager` 的分工（**这是"名字权威源"问题的答案**）
//!
//! `graphwar_graphics_manager` 的 `+0x18 / +0x48 / +0x78` 三张表**不是玩家名字**：
//! 它们的三对 setter 叫 `set_skin_graphics` / `set_face_graphics` / `set_hat_graphics`，
//! 发的是 51 / 53 / 55 三条 `*_graphics_info_event`，值是**外观资源名**（同样是 `String`）。
//! 三张表与本模块的 `HashMap<u32,String>` 形状一致，这是"看起来像名字"的唯一原因。
//!
//! 〔观测〕显示端从名字管理器读取玩家名，准备页缺名时跳过文本写入。
//! `fixtures/setup_rows_truth.jsonl` 单独区分了缺名与已有空字符串。
//!
//! ## 6. 表与哈希种子
//!
//! 〔观测〕`0x519053` 使用 `self+0x18` 的表基，`0x519057` 使用 `self+0x38`
//! 的 `RandomState`。二者同属名字表，各字段偏移见下节。
//!
//! ## 7. 72 B 布局：`new` 的写指令逐条（任务 74，G1 结案）
//!
//! `docs/161` §4 的 G1（"`+0x38`→`+0x48` 那 8 字节没有写入点 / 基址口径 `0x50` vs `0x58`"）
//! 本轮在 x86 `0x519100` 上逐条读完，**两个问题都是同一个误读**：
//!
//! ```text
//! 0x519126 alloc(size 0x60, align 8)          ← RcInner(16) + RefCell<M>(80)，M = 72
//!   rbx = 盒基：+0x00 strong / +0x08 weak / +0x10 RefCell borrow 标志
//!   M 基 = rbx + 0x18 = RefCell 的 +0x08
//!     M+0x00 ← rbx            0x519183      Weak<RefCell<Self>>（`Rc::new_cyclic_in` 的自句柄）
//!     M+0x08 ← rsi            0x519187      构造第 2 实参
//!     M+0x10 ← rdx            0x51918b      构造第 3 实参
//!     M+0x18 ← [0x961fe8]     0x51919a      ctrl(=0x19c030 空组) + bucket_mask(=0)
//!     M+0x28 ← [0x961ff8]     0x51918f      growth_left(=0) + items(=0)
//!     M+0x38 ← rax(thread_rng) 0x5191a5     RandomState.k0
//!     M+0x40 ← rdx(thread_rng) 0x5191a9     RandomState.k1   ← 上一轮说"没写入"的就是它
//! ```
//!
//! ⇒ ① **基址口径**：盒是 `0x60`（= 16 + 80），不是 `0x50` 也不是 `0x58`；
//! `0x58` 那个数是 `RcInner(16) + 64`，按 64 字节的 manager 猜的，本模块是 72。
//! ② `+0x38` 起那 16 字节是 `RandomState`（两个 `u64`），**不是 8 字节标志 + 8 字节空洞**；
//! 72 B 的每一个字节都有写入点，**没有未解字段**。表 = `+0x18`（ctrl..items 32 B）、
//! hasher = `+0x38`（16 B，`+0x48` = 表尾）。
//!
//! ## 8. 事件流接线（任务 74 就地复核，x86 逐条；`wired` 的第二件）
//!
//! ```text
//! new 0x519100
//!   0x5191f0 lea rsi,[0x1c63fb] 'new_connection_event' + 0x5191fe mov edx,0x14
//!   0x5191f7 lea r8,<0x9627e0>  +0x20 = 0x962800 → 0x5190c0 → lea rsi,[0x518f10]
//!   0x519209 call [0x9bac88] → 0x3d38f0     == subscribe_to_event
//!   0x51923c lea rsi,[0x1c646d] 'entity_removed_event' + 0x51924a mov edx,0x14
//!   0x519243 lea r8,<0x962808>  +0x20 = 0x962828 → 0x5190e0 → lea rsi,[0x519030]
//!   0x519255 call [0x9bac88]
//!
//! 发（两处，tag word 0x8000_0000_0000_003c = 60）
//!   send_all_info_events 0x518f10: 0x518fcd movabs 0x8000…003c ; 0x518fe5 call [0x9bac80] → 0x3d3530
//!   set_name 0x519350: 0x5193af movabs 0x8000…0000 后 +0x3c ⇒ 60 ; 0x5193e8 call [0x9bac80]
//!   handle_entity_removed_event 0x519030: **体内零 `add_event`** ⇒ 删一条不发事件
//! ```
//!
//! ## 9. 复跑
//!
//! ```bash
//! .reference/venv/bin/python tools/manager_constructor_oracle.py --check
//! .reference/venv/bin/python tools/addr_probe.py dis    0x519100   # 2 条订阅 + 72 B 全部写入点
//! .reference/venv/bin/python tools/addr_probe.py dis    0x518f10   # 广播 60
//! .reference/venv/bin/python tools/addr_probe.py dis    0x519350   # set_name 60
//! .reference/venv/bin/python tools/addr_probe.py dis    0x5190c0   # 跳板 → 0x518f10
//! .reference/venv/bin/python tools/addr_probe.py dis    0x5190e0   # 跳板 → 0x519030
//! ```
```

## Item & Inline Reverse-Engineering Comments

### `L148` — const EVENT_NAME_INFO: u16 = 60

```rust
/// `name_info_event` 的判别值。
```

### `L150` — const EVENT_NAME_REQUEST: u16 = 59

```rust
/// `name_request_event` 的判别值（本模块**不发**，见模块文档 §4）。
```

### `L152` — const EVENT_NEW_CONNECTION: u16 = 5

```rust
/// `new_connection_event` 的判别值（订阅 1）。
```

### `L154` — const EVENT_ENTITY_REMOVED: u16 = 14

```rust
/// `entity_removed_event` 的判别值（订阅 2）。
```

### `L157` — const NAME_MAP_OFFSET: usize = 0x18

```rust
/// 名字表在 `self` 里的起始偏移。
```

### `L159` — const NAME_MAP_HASHER_OFFSET: usize = 0x20

```rust
/// 名字表 hasher 相对表基的偏移（`hash(self + 0x38)`）。
```

### `L161` — const NAME_MAP_ENTRY_SIZE: usize = 0x20

```rust
/// 名字表 entry 的字节数（`shl eax, 5` ⇒ 32 = u32 key + 24 字节 `String` + 对齐）。
```

### `L163` — const RC_BOX_SIZE: usize = 0x60

```rust
/// `Rc<RefCell<Self>>` 盒的字节数：`0x519126` 的 `alloc(0x60, 8)` = RcInner(16) + RefCell(80)。
```

### `L165` — const SELF_WEAK_OFFSET: usize = 0x00

```rust
/// 自句柄（`Weak<RefCell<Self>>`）在 `Self` 里的偏移（写入点 `0x519183`）。
```

### `L167` — const HASHER_SIZE: usize = 0x10

```rust
/// `RandomState` 的字节数 = 两个 `u64`（`+0x38`→`+0x48` 这段**不是**空洞，见模块文档 §7）。
```

### `L170` — const NAME_INFO_STRING_OFFSET: usize = 0x00

```rust
/// `NameInfo`(60) 载荷里 `String` 的偏移。
```

### `L172` — const NAME_INFO_PLAYER_OFFSET: usize = 0x18

```rust
/// `NameInfo`(60) 载荷里 `player_id` 的偏移。
```

### `L175` — struct Subscription

```rust
/// 一条订阅。
```

### `L178` — `struct Subscription`

```rust
/// 事件名。
```

### `L180` — `struct Subscription`

```rust
/// 判别值。
```

### `L182` — `struct Subscription`

```rust
/// 处理方法名。
```

### `L186` — const SUBSCRIPTIONS: [Subscription; 2] = [

```rust
/// `GraphwarNameManager::new` 的两条订阅（逐位，见模块文档 §2）。
```

### `L200` — struct NameInfo

```rust
/// `name_info_event`(60) 的载荷（`String` + `u32`，见模块文档 §3）。
```

### `L203` — `struct NameInfo`

```rust
/// 载荷 `+0x00`：名字（Rust `String`，字段序 cap/ptr/len）。
```

### `L205` — `struct NameInfo`

```rust
/// 载荷 `+0x18`：玩家 id。
```

### `L210` — const TAG: u16 = EVENT_NAME_INFO
- Scope: `impl NameInfo`

```rust
/// 事件判别值。
```

### `L212` — const PAYLOAD_SIZE: usize = 0x20
- Scope: `impl NameInfo`

```rust
/// 载荷字节数（24 字节 `String` + 4 字节 id + 4 字节对齐）。
```

### `L214` — const STRING_SIZE: usize = 24
- Scope: `impl NameInfo`

```rust
/// 载荷里 `String` 的字节数。
```

### `L216` — fn tag_word() -> u64
- Scope: `impl NameInfo`

```rust
/// 完整 tag word。
```

### `L231` — struct GraphwarNameManager

```rust
/// 〔观测〕Linux `0x519100`。头部三个指针和数据表共 72 B。
```

### `L275` — fn set_name(&mut self, player_id: u32, name: String)
- Scope: `impl GraphwarNameManager`

```rust
/// 0x51936a 克隆入表，0x5193c5..0x5193e8 将调用者的 String 移进事件。
```

### `L284` — fn send_all_info_events(&mut self)
- Scope: `impl GraphwarNameManager`

```rust
/// 0x518f10 依桶序重播。每条单独借用队列，只为事件克隆一次表内字符串。
```

### `L294` — fn handle_entity_removed_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarNameManager`

```rust
/// 0x519047 检查 tag 14。删除缺失的键也不发事件。
```

### `L302` — fn take_outbox(&mut self) -> Vec<Event>
- Scope: `impl GraphwarNameManager`

```rust
/// 仅供独立测试取走私有队列。
```

### `L312` — fn outbox_len(&self) -> usize
- Scope: `impl GraphwarNameManager`

```rust
/// 队列长度。
```

### `L317` — fn get_name(&self, player_id: u32) -> Option<String>
- Scope: `impl GraphwarNameManager`

```rust
/// Windows 0x1738c0。0x17398f 调用 String::clone，缺项在 0x173979 返回 None。
```

### `L322` — fn len(&self) -> usize
- Scope: `impl GraphwarNameManager`

```rust
/// 表里有多少人。
```

### `L327` — fn is_empty(&self) -> bool
- Scope: `impl GraphwarNameManager`

```rust
/// 表是否为空。
```

### `L357–L358` — fn layout_covers_all_seventy_two_bytes()
- Scope: `mod inline_tests`

```rust
/// 72 B 布局的三个结论（模块文档 §7，G1 结案）：盒 0x60、自句柄 `+0x00`、
/// hasher **16** 字节 ⇒ `+0x18` 表 + 32 B + `+0x38` hasher 16 B = 72，没有空洞。
```

### `L371` — fn new_registers_the_two_subscriptions()
- Scope: `mod inline_tests`

```rust
/// `new` 的两条订阅在代码侧落地（顺序 = `0x519209` 后 `0x519255`）。
```
