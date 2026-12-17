# Reverse-Engineering Annotations: `src/graphwar_lan_broadcaster_v6.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_lan_broadcaster_v6.rs`)
- **Current location**: `src/graphwar_lan_broadcaster_v6.rs`
- **Migrated comment lines**: 104 full-line comments (69 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L61`

```rust
//! `graphwar_lan_broadcaster_v6`：局域网房间广播器 —— UDP / IPv6 组播 `ff02::1` /
//! 明文 JSON / **数据报分帧**，**同时**收别人的广播。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! ## 1. 函数清单（arm64 `.symtab` 权威：模块 `graphwarrust::graphwar_lan_broadcaster_v6`）
//!
//! | 函数 | arm64 vaddr / 字节 | x86 vaddr / 字节 | 比 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `get_game_info` | `0x3ddce8` / 460  | `0x457110` / 418 | 0.909 | 按发送方地址查房间表 | **观测**（双端） |
//! | `set_room_info` | `0x3ddeb4` / 432  | `0x4572c0` / 448  | 1.037 | 写本机房间信息（含地址串） | **观测** |
//! | `new`           | `0x3de064` / 312  | `0x457480` / 384  | 1.231 | 解析组播地址、建表、起表 | **观测** |
//! | `start`         | `0x3de19c` / 372  | `0x457600` / 400  | 1.075 | bind `::` → join 组播 → 非阻塞 | **观测** |
//! | `process`       | `0x3de310` / 2040 | `0x457790` / 2208 | 1.082 | 收 → 过期清理 → 到点发 | **观测** |
//!
//! `new` 的尺寸比 1.231 略超 0.61–1.19 的闸，但 `fixtures/name_to_addr.tsv` 给了它
//! **唯一锚** `src/graphwar_lan_broadcaster_v6.rs:35:51`（两侧一对一），所以归属以锚为准，
//! 尺寸不参与判定。`get_game_info` 的地址来自 JoinButton 两端调用链：
//! `0x4f0212 → [0x9bbbc0] → 0x457110` 和 `0x449174 → 0x3ddce8`，见 `tools/room_lookup_oracle.py`。
//!
//! ## 2. 结构（字段偏移 **观测**：`new` 的写点 + `process`/`get_game_info` 的读点）
//!
//! | 偏移 | 类型 | 含义 | 证据 |
//! |---|---|---|---|
//! | `+0x00` | `u64` | 房间信息哨兵：`new` 写 `i64::MIN`，`process` 见到它就**不发**广播 | `0x3de130` / `0x3de7b0` |
//! | `+0x48` / `+0x50` | `Instant{secs,nanos}` | **上一次广播的时刻**（`new` 用 `Instant::now()` 初始化） | `0x3de134` / `0x3de7bc` |
//! | `+0x58` | `u16` | 目标 `SocketAddr` 的判别值（`new` 写 `1` = V6） | `0x3de104` |
//! | `+0x5c`..`+0x6c` | 16 B | 目标组播地址（来自 `ff02::1`） | `0x3de0fc` / `0x3de118` |
//! | `+0x6c`/`+0x70` | `u32`×2 | `flowinfo` / `scope_id`（都清 0） | `0x3de120` |
//! | `+0x74` | `u16` | 目标端口（`new` 的入参） | `0x3de128` |
//! | `+0x78` | `*mut u8` | 房间表 hashbrown 的 **ctrl 指针** | `0x3ddd18` |
//! | `+0x80` | `usize` | 房间表 `bucket_mask`（`get_game_info` 里 `and` 它取桶） | `0x3ddd3c` |
//! | `+0x88` | `usize` | `growth_left` | 清理循环 `0x3de76c` |
//! | `+0x90` | `usize` | **条目数**（`0` ⇒ `get_game_info` 直接返回 `None`） | `0x3ddce8` 首条指令 |
//! | `+0x98` | 16 B | `RandomState`（表的 hasher） | `0x3ddd00` `hash_one(&self+0x98,…)` |
//! | `+0xa8` | 16 B | `ff02::1` 的副本（join 用） | `0x3de0f8` |
//! | `+0xb8` | `i32` | UDP socket 的 fd；**`-1` = 还没 bind** | `0x3de0f0` / `0x3de38c` |
//! | `+0xbc` | `u16` | 同 `+0x74` 的端口副本（`start` 里 bind 用） | `0x3de10c` |
//!
//! 上表为 ELF。其结构总长 **`0xc0` = 192 字节**：`GraphwarBackend::start_lan_broadcaster` 把它整块
//! 拷进 `backend+0x110`，拷的就是 6 条 `ldp q/stp q` = `6×32`（`0x407258`…`0x407284`）。
//! Windows x64 的 `0x12eec3` 拷贝 200 B，`0x190d31/44/4b` 依次写
//! `+0xa8` 的 SOCKET、`+0xb0` 的组播地址、`+0xc0` 的端口。
//! 房间表桶步长 **`0x78` = 120 B**，与 `graphwar_lan_vbox` 记的常量一致（那是对同一张表的第二处观测）。
//!
//! ## 3. 直接复核
//!
//! [逐位] `tools/lan_lifetime_oracle.py` 对 Linux、Android 的输出逐项比较，
//! 包括 `set_room_info` 的九个入参、发送字节和每次 `get_game_info` 的桶内指针。
//! 用受控时钟和 UDP 调用返回值驱动原版入口。真实网卡的组播可达性不在该对拍内。
//!
//! [观测] `0x457865` / `0x3de3b8` 只收一包，缓冲 1000 字节。有效 UTF-8
//! 再按裸 GameInfo 解码，地址以发送方为准，只替换端口。原始发送地址作键，
//! 收到后先覆盖，再删去已满 10 秒的记录。收包错误中只有 WouldBlock 继续。
//! `0x457c30..0x457c65` 要求有本机房间且严格超过一秒，发向 `[ff02::1]:port`，
//! 没有长度前缀、换行或 NUL。即使发送失败也在 `0x457daa` 重新取时。
//!
//! [推断] `+0` 是 Option<GameInfo>，外层广播槽又复用 String 容量的空余编码。
//! `0x8000_0000_0000_0000` 表示还没设置房间，末位 1 表示整个槽为空。
//! [观测] 默认端口来自 RootNode，重写参数和验证命令见 docs/09-network.md。
```

## Item & Inline Reverse-Engineering Comments

### `L75–L78` — const DEFAULT_BROADCAST_PORT: u16 = 42968

```rust
/// 原版 `GraphwarRootNode::init` 写入的默认 LAN 广播 UDP 端口。
///
/// 档位：**逐位**（Android 2.0.60 arm64 `GraphwarRootNode::init` 写入 `42968` 到
/// `GraphwarRootNode` 广播端口字段，并由所有 `start_lan_broadcaster` 调用点读出透传）。
```

### `L81–L82` — const GROUP_ADDR_V6: &str = "ff02::1"

```rust
/// 组播组地址字面量，**7 字节**。档位：**逐位**（arm64 `.rodata 0x19be2e` +
/// `mov w1,#7`；x86 `0x1c0f0d`）。
```

### `L85–L87` — const BIND_ADDR: &str = "::"

```rust
/// `start` 里 bind 的本地地址字面量，**2 字节**。档位：**逐位**
/// （arm64 `.rodata`，`start` 的 `IpAddr::from_str`；x86 `0x1c0f14` 的 `::`）。
/// 绑 `::`（unspecified）才能收到组播。
```

### `L90–L91` — const LOCAL_ADDR: &str = "::1"

```rust
/// `set_room_info` 里拼进广播的**本机**地址字面量，**3 字节**。档位：**逐位**
/// （arm64 `0x3ddf08` `IpAddr::from_str`；x86 `0x1c0e35` `::1`）。
```

### `L94` — const RECV_BUF: usize = 1000

```rust
/// 收包缓冲大小 = `0x3e8`。档位：**逐位**（`0x3de398 mov w2,#0x3e8`）。
```

### `L97` — const ENTRY_TTL_SECS: u64 = 10

```rust
/// 一条广播的存活时间（秒）：`secs >= 10` 即删。档位：**逐位**（`0x3de6e4 cmp x0,#0xa`）。
```

### `L100–L101` — const BROADCAST_PERIOD_SECS: u64 = 1

```rust
/// 广播周期（秒）：`elapsed > 1s` 才发。档位：**逐位**
/// （`0x3de7c8`/`0x3de7cc`/`0x3de7d4` 三段比较合成 `> 1s`）。见模块文档 §3。
```

### `L104–L105` — const BUCKET_STRIDE: usize = 0x78

```rust
/// 房间表桶步长（字节）`0x78`。档位：**观测**（`0x3de6bc mov w9,#0x78`；
/// 与 `graphwar_lan_vbox` 的同一常量互相印证）。
```

### `L108` — const OFF_ROOMS: usize = 0x78

```rust
/// 房间表 hashbrown 各字段的结构偏移。档位：**观测**（见模块文档 §2 表）。
```

### `L110` — const OFF_ROOMS_LEN: usize = 0x90

```rust
/// 条目数偏移。
```

### `L112` — const OFF_ROOMS_HASHER: usize = 0x98

```rust
/// hasher 偏移。
```

### `L115` — const FD_NONE: i32 = -1

```rust
/// "socket 还没 bind" 的 fd 值。档位：**观测**（`0x3de0f0 str w8,#-1` / `0x3de384`）。
```

### `L118` — const STRUCT_SIZE: usize = 0xc0

```rust
/// ELF 结构总长（`0xc0`）。档位：**观测**（6×32 字节整块拷贝，`0x407258`…`0x407284`）。
```

### `L121` — const VBOX_ROOM_TABLE_OFF: usize = 0x1a0

```rust
/// 模块容器 +0x128 的广播槽再加 +0x78。VBox 和 JoinButton 读同一张表。
```

### `L124` — struct LanGameInfoInt

```rust
/// 广播内容与收到它的时刻。Mac 2.0.53 和 2.0.54 的 x86_64 迭代器符号给出类型名。
```

### `L128` — `struct LanGameInfoInt`

```rust
/// 广播里的 9 字段房间信息。
```

### `L130` — `struct LanGameInfoInt`

```rust
/// 收到时刻（`process` 里 `Instant::now()`，清理时用来算年龄）。
```

### `L134–L135` — struct GraphwarLanBroadcasterV6

```rust
/// [观测] Linux 0x457480 / Android 0x3de064，64 位 Unix 上整个对象 192 字节。
/// 类型名依据用法推断。Windows 的 SOCKET 宽度与 Unix fd 不同。
```

### `L165–L166` — fn start(&mut self) -> io::Result<SocketAddr>
- Scope: `impl GraphwarLanBroadcasterV6`

```rust
/// 0x457696..0x457749 / 0x3de22c..0x3de2cc。先绑定再替换旧 socket。
/// 加组失败仍设置非阻塞。错误只通过返回值报告给宿主。
```

### `L204` — fn set_room_info(
- Scope: `impl GraphwarLanBroadcasterV6`

```rust
/// 0x4572c0 / 0x3ddeb4。第五个实参为游戏服务器端口，广播端口保持原值。
```

### `L246` — fn receive(
- Scope: `impl GraphwarLanBroadcasterV6`

```rust
/// 0x457b65..0x457b78 只改端口。保留 IPv6 scope、flowinfo 和映射地址的原始族。
```

### `L275` — fn get_game_info(&self, from: &SocketAddr) -> Option<&GameInfo>
- Scope: `impl GraphwarLanBroadcasterV6`

```rust
/// Linux 0x457110 / Android 0x3ddce8。命中返回桶基址 +32。
```

### `L294` — fn stop(&mut self)
- Scope: `impl GraphwarLanBroadcasterV6`

```rust
/// PE 0x190e20。释放现有套接字，保留房间表、本地广播内容与时钟。
```

### `L299` — fn process(&mut self) -> LanTickSummary
- Scope: `impl GraphwarLanBroadcasterV6`

```rust
/// 0x457790 / 0x3de310。每帧一次 recv_from，再维护房间表并检查广播时钟。
```

### `L349` — fn is_group_target(addr: &SocketAddr, port: u16) -> bool

```rust
/// 广播目标是不是"组播 + 期望端口"（`start` 的 join 参数检查）。
```

### `L398` — `mod tests > fn broadcast_period_is_one_second()`

```rust
// 0.9 s：不发
```

### `L400` — `mod tests > fn broadcast_period_is_one_second()`

```rust
// 正好 1.0 s：**不发**（判据是 > 1s，不是 >=）
```

### `L402` — `mod tests > fn broadcast_period_is_one_second()`

```rust
// 1.001 s：发
```

### `L450` — `mod tests > fn dedup_is_by_sender_address()`

```rust
// 换个发送方、同样房名 ⇒ 两条
```

### `L504–L506` — fn lan_lifetime_matches_supplied_binaries()
- Scope: `mod tests`

```rust
/// Replay the two original ELFs' observations with synthetic UDP boundaries.
/// Real loopback descriptors stand in for the recorded fds. Forced join and
/// nonblocking failures are observations of the original, not local OS tests.
```
