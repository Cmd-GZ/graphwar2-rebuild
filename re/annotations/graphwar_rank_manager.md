# Reverse-Engineering Annotations: `src/graphwar_rank_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_rank_manager.rs`)
- **Current location**: `src/graphwar_rank_manager.rs`
- **Migrated comment lines**: 159 full-line comments (82 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L122`

```rust
//! 段位：`GraphwarRankManager`（`player_id → 段位值` 一张表 + 一条广播）。
//!
//! 本模块回答三件事：**段位从哪来**、**`RankInfo`(67) 的载荷到底几个字段**、
//! **"分数 → 段位"的换算在不在本模块**（→ 不在，§4 是可复现的负结果）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! ## 1. 函数清单（4 个，全部已定位）
//!
//! | 函数 | x86 vaddr / 字节 | arm64 vaddr / 字节 | 源码行 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `new` | `0x454f30` / 352 | `0x498d2c` / 396 | 33 | 订阅 `new_connection_event` + `entity_removed_event` | 逐位 |
//! | `set_rank` | `0x455090` / 208 | `0x498eb8` / 212 | 61 | 写/删一张表 + 发 `RankInfo`(67) | 逐位 |
//! | `send_all_info_events` | `0x454d80` / 256 | `0x498b5c` / 252 | 73 | 遍历整表逐条发 (67) | 逐位 |
//! | `handle_entity_removed_event` | `0x454e80` / 112 | `0x498c58` / 120 | 83 | 删一条 | 观测 |
//!
//! 函数名与订阅目标见 `fixtures/manager_callbacks.tsv` 和 `fixtures/function_coverage.tsv`。
//! x86 ÷ arm64 尺寸比 = 0.89 / 0.98 / 1.02 / 0.93，全部落在 0.61–1.19 内。
//!
//! ## 2. 数据形状（逐位）
//!
//! 一张表，在 `self + 0x18`，hashbrown 步长 8 ⇒ `HashMap<u32, u32>`：
//!
//! ```text
//! +0x18 ctrl        +0x20 bucket_mask
//! +0x28 growth_left +0x30 items
//! +0x38 RandomState            ← hasher 在表基 + 0x20
//! ```
//!
//! 依据：`set_rank` 的删除支 `hash(self + 0x38, &key)`；
//! `send_all_info_events` 里 `shl eax, 3`（x86）取桶、`movq xmm0, [rcx - 8]` 取整个 entry。
//!
//! ⚠️ **`docs/112` §5.3 的"两张 map"是误读**：x86 的 `find(self+0x38, &A)` /
//! `remove(self+0x18…)` 里 `self+0x38` 是**同一张表（基址 0x18）的 hasher**，
//! 不是第二张表；arm64 的 `add x0, x22, #0x38 ; bl <hash>` 直接证明了这一点。
//!
//! ## 3. `RankInfo`(67) 的载荷：**三个 dword**（逐位，两条独立编码互校）
//!
//! arm64 `set_rank` 尾段：
//!
//! ```text
//! stp w21, w19, [sp, #0x10]   ; +0x10 = B, +0x14 = C
//! str w20,       [sp, #0x18]  ; +0x18 = A
//! mov x8, #0x43 ; movk x8, #0x8000, lsl #48
//! str x8, [sp, #0x8]          ; 载荷起点 +0x08 = tag
//! emit(self[8] + 0x18, sp + 8)
//! ```
//!
//! ⇒ 载荷 = `{ +0x08 = B（u32）, +0x0c = C（u32）, +0x10 = A（u32）}`。
//! x86 侧同一函数写 `[rsp+0x18]=edx` / `[rsp+0x1c]=ecx` / `[rsp+0x20]=esi`
//! （载荷基址 `rsp+0x10`，所以相对载荷同样是 `+8/+0xc/+0x10`）——**逐位吻合**。
//!
//! `send_all_info_events` 侧：`pshufd 0xe1` 把 entry 的 `(key,value)` 交换后写
//! `+0xc`，并给 `+8` 写常量 **1** ⇒ 广播时 `+8` 恒为 1。
//!
//! 〔观测〕`GraphwarEvent` 的 `RankInfo` 和 `RankRequest` 依次序列化
//! `entity_id`（`0x3cc060`）和 `rank`（`0x3cc4b0`，`Option<u32>`）。
//! 内存中 `+8` 和 `+0xc` 共同表示后一个字段，`+0x10` 是实体 id。`None` 时
//! `+0xc` 不参与比较。`tools/appearance_sync.py` 覆盖撤销、`Some(0)` 和
//! `Some(u32::MAX)`。线上字段序见 `graphwar_event::RankInfoEvent`。
//!
//! ## 4. "分数 → 段位"的换算**不在本模块**（可复现的负结果）
//!
//! 4 个函数里**没有** `div` / `sdiv` / `udiv`、没有阈值 `cmp` 立即数、没有任何
//! 22 项表。它们只做三件事：读/写一张 `HashMap<u32,u32>`、订阅两条事件、把表内容广播成 (67)。
//!
//! ## 5. 段位从哪来（问题的正面答案）
//!
//! arm64 全量扫描 `bl 0x498eb8`（`set_rank`）只有 **2 个调用点**：
//!
//! | 调用点 | 所在函数 |
//! |---|---|
//! | `0x3e4fe4` | `GraphwarRemoteEventHandler::handle_client_remote_event`（`0x3e3ad0`） |
//! | `0x3e7000` | `GraphwarRemoteEventHandler::handle_server_remote_event`（`0x3e6df0`） |
//!
//! 〔观测〕本管理器的赋值入口是远端消息。普通客户端发布的段位来自本地战役。
//! `GraphwarLocalPlayerManager` 在 Linux `0x51a408..0x51a451` 调 `0x418170`，
//! 从 `user://campaign.save` 读进度，随名字和三种外观发出 `RankRequest`(66)。
//! 常规请求使用 `Some(level.unwrap_or(0))`。服务端核验玩家归属后经本模块
//! 发 `RankInfo`(67)。详见 `docs/10-campaign.md`。
//!
//! ## 6. 边界
//!
//! 〔未知〕22 张等级图只说明有编号 0..21 的资源。接收侧可存储的段位值域
//! 和正常战役能够发布的等级要分开看。删除回调由订阅跳板和直接执行确认。
//!
//! ## 7. 事件流接线（任务 74 就地复核，x86 逐条；`wired` 的第二件）
//!
//! 上一轮（`docs/161` §3.1）给的是 arm64 侧的名字/长度；本轮把 **x86 侧**的
//! 订阅闭包跳板与发事件点逐条读了一遍（复跑命令见 §8），**两侧同位**：
//!
//! ```text
//! new 0x454f30
//!   0x454f9c lea rsi,[0x1c0eef] 'new_connection_event' + 0x454faa mov edx,0x14
//!   0x454fa3 lea r8,<0x9567d8>   +0x20 = 0x9567f8 → 0x454f10 → lea rsi,[0x454d80]
//!   0x454fb5 call [0x9bac88] → 0x3d38f0      == subscribe_to_event
//!   0x454fed lea rsi,[0x1c0e12] 'entity_removed_event' + 0x454ffb mov edx,0x14
//!   0x454ff4 lea r8,<0x956800>   +0x20 = 0x956820 → 0x454ef0 → lea rsi,[0x454e80]
//!   0x455006 call [0x9bac88] → 0x3d38f0
//!
//! 发（两处，都是 tag word 0x8000_0000_0000_0043 = 67）
//!   send_all_info_events 0x454d80: 0x454e0c [rsp+8]=1 ; 0x454e07 movq xmm0,[rcx-8]
//!      0x454e14 pshufd xmm0,0xe1 ; 0x454e19 [rsp+0xc]=xmm0 ; 0x454e1f movabs …43
//!      0x454e35 call [0x9bac80] → 0x3d3530     == add_event
//!   set_rank 0x455090: 0x4550fe [rsp+0x18]=edx(op) / 0x455103 [rsp+0x1c]=ecx(rank)
//!      0x455107 [rsp+0x20]=esi(player) / 0x45510b movabs …43 / 0x45511f call [0x9bac80]
//!   handle_entity_removed_event 0x454e80: **体内零 `add_event`** ⇒ 删一条不发事件
//! ```
//!
//! ⇒ 两个方向都指到指令：**订阅 2 条**（名字/长度/跳板/处理器）+ **发布 2 处**（tag 67）。
//! 共享处理器按两条订阅回调，更新和重播都写入同一队列。见 `tools/manager_sync_oracle.py`。
//!
//! ## 8. 复跑
//!
//! ```bash
//! .reference/venv/bin/python tools/addr_probe.py dis    0x454f30      # 2 条订阅
//! .reference/venv/bin/python tools/addr_probe.py dis    0x454d80      # 广播 67
//! .reference/venv/bin/python tools/addr_probe.py dis    0x455090      # set_rank 67（cmp edx,1 分叉）
//! .reference/venv/bin/python tools/addr_probe.py dis    0x454f10      # 跳板 → 0x454d80
//! .reference/venv/bin/python tools/addr_probe.py dis    0x454ef0      # 跳板 → 0x454e80
//! ```
```

## Item & Inline Reverse-Engineering Comments

### `L126` — const EVENT_RANK_INFO: u16 = 67

```rust
/// `rank_info_event` 的判别值。
```

### `L128` — const EVENT_RANK_REQUEST: u16 = 66

```rust
/// `rank_request_event` 的判别值（本模块**不发**，发起侧在 `local_player_manager`）。
```

### `L130` — const EVENT_NEW_CONNECTION: u16 = 5

```rust
/// `new_connection_event` 的判别值（订阅 1）。
```

### `L132` — const EVENT_ENTITY_REMOVED: u16 = 14

```rust
/// `entity_removed_event` 的判别值（订阅 2）。
```

### `L135` — const RANK_MAP_OFFSET: usize = 0x18

```rust
/// 段位表在 `self` 里的起始偏移。
```

### `L137` — const RANK_MAP_HASHER_OFFSET: usize = 0x20

```rust
/// 段位表 hasher 相对表基的偏移（`hash(self + 0x38)`）。
```

### `L140` — const RANK_INFO_FLAG_OFFSET: usize = 0x08

```rust
/// `RankInfo`(67) 载荷里"有无段位"字段的偏移。
```

### `L142` — const RANK_INFO_VALUE_OFFSET: usize = 0x0c

```rust
/// `RankInfo`(67) 载荷里段位值的偏移。
```

### `L144` — const RANK_INFO_PLAYER_OFFSET: usize = 0x10

```rust
/// `RankInfo`(67) 载荷里 `player_id` 的偏移。
```

### `L146` — const RANK_INFO_FLAG_SET: u32 = 1

```rust
/// 广播时 `+0x08` 的恒定值。
```

### `L149` — struct Subscription

```rust
/// 一条订阅。
```

### `L152` — `struct Subscription`

```rust
/// 事件名。
```

### `L154` — `struct Subscription`

```rust
/// 判别值。
```

### `L156` — `struct Subscription`

```rust
/// 处理方法名。
```

### `L160` — const SUBSCRIPTIONS: [Subscription; 2] = [

```rust
/// `GraphwarRankManager::new` 的两条订阅（逐位）。
```

### `L174` — struct RankInfo

```rust
/// `rank_info_event`(67) 的诊断视图。flag 为 0 时 rank 字无定义。
```

### `L177` — `struct RankInfo`

```rust
/// `+0x08`：1 = 有段位，0 = 撤销。
```

### `L179` — `struct RankInfo`

```rust
/// `+0x0c`：段位值。
```

### `L181` — `struct RankInfo`

```rust
/// `+0x10`：玩家 id。
```

### `L186` — const TAG: u16 = EVENT_RANK_INFO
- Scope: `impl RankInfo`

```rust
/// 事件判别值。
```

### `L188` — const PAYLOAD_SIZE: usize = 12
- Scope: `impl RankInfo`

```rust
/// 载荷字节数（三个 dword）。
```

### `L190` — fn tag_word() -> u64
- Scope: `impl RankInfo`

```rust
/// 完整 tag word。
```

### `L195` — fn triple(&self) -> (u32, u32, u32)
- Scope: `impl RankInfo`

```rust
/// 按偏移读取 `(flag, rank, player_id)` 原始三元组。
```

### `L201` — const SET_RANK_INSERT: u32 = 1

```rust
/// 旧诊断接口中 `Some` 的判别值。运行时 API 使用 `Option<u32>`。
```

### `L213` — struct GraphwarRankManager

```rust
/// 〔观测〕Linux `0x454f30`。头部三个指针和数据表共 72 B。
```

### `L257` — fn set_rank(&mut self, player_id: u32, rank: Option<u32>)
- Scope: `impl GraphwarRankManager`

```rust
/// Linux 0x455090 接收可选段位。先改表再发 67，空值即使未删到也广播。
```

### `L270` — fn send_all_info_events(&mut self)
- Scope: `impl GraphwarRankManager`

```rust
/// 0x454d80。新连接收到的 67 全是 Some，按原表桶序逐项发布。
```

### `L280` — fn handle_entity_removed_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarRankManager`

```rust
/// 0x454e80。实体移除只删表，不发送撤销。标签不符在 0x454ee0 显式 panic。
```

### `L288` — fn take_outbox(&mut self) -> Vec<Event>
- Scope: `impl GraphwarRankManager`

```rust
/// 仅供独立测试取走私有队列。
```

### `L294` — fn outbox_len(&self) -> usize
- Scope: `impl GraphwarRankManager`

```rust
/// 队列长度。
```

### `L299` — fn get_rank(&self, player_id: u32) -> Option<u32>
- Scope: `impl GraphwarRankManager`

```rust
/// Windows 0x11c560。命中分支 0x11c620 返回表内 u32，包括零值。
```

### `L304` — fn len(&self) -> usize
- Scope: `impl GraphwarRankManager`

```rust
/// 表里有多少人。
```

### `L309` — fn is_empty(&self) -> bool
- Scope: `impl GraphwarRankManager`

```rust
/// 表是否为空。
```

### `L352` — fn new_registers_the_two_subscriptions()
- Scope: `mod inline_tests`

```rust
/// `new` 的两条订阅在代码侧落地（顺序 = `0x454fb5` 后 `0x455006`）。
```

### `L365–L366` — fn outbox_tracks_the_two_emitters()
- Scope: `mod inline_tests`

```rust
/// 发方向两处：`set_rank` 两条路各一条 (67)，`send_all_info_events` 按表长重播，
/// `handle_entity_removed_event` **一条都不发**（`0x454e80` 体内零 `add_event`）。
```

### `L386` — `mod inline_tests > fn outbox_tracks_the_two_emitters()`

```rust
// 撤销支同样发一条（`0x45511f` 在 `cmp edx,1` 的分叉**之后**，两条路共用）。
```
