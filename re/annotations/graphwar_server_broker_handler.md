# Reverse-Engineering Annotations: `src/graphwar_server_broker_handler.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_server_broker_handler.rs`)
- **Current location**: `src/graphwar_server_broker_handler.rs`
- **Migrated comment lines**: 122 full-line comments (61 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L26`

```rust
//! `graphwar_server_broker_handler`：**Global 一路的房间表**——浏览大厅时连 broker、
//! 把 `GameInfo` 累积成表，供大厅读。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! ## 1. 无 Location 的入口
//!
//! **观测**。Linux `0x515521`、`0x51552d` 经 GOT `0x9bbd58`、`0x9bbd68`
//! 依次到 `new` 和 `start`。Android `0x4077f0`、`0x4077fc` 分别调 `0x489d64`、
//! `0x489fa8`。两个后端均先检查 `+0x228`，调用返回后装入 56 字节。
//! `tools/broker_lifetime_oracle.py` 在两端从后端入口执行到线程分离，接着把
//! 捕获的 40 字节交给线程虚表入口（Linux `0x43b210`，Android `0x491590`）。
//! `tools/room_lookup_oracle.py` 从两端 JoinButton 回调和单独查表入口核对返回值。
//!
//! ## 2. 处理器与共享连接
//!
//! | 偏移 | 用途 | 证据 |
//! |---|---|---|
//! | +0 | 共享连接的 Arc 指针 | `0x4585e0`、`0x489d64` 分配 80 字节，强弱计数初始均为 1 |
//! | +8 | 房间表（ctrl、mask、growth_left、len、两颗种子） | `0x458030`、`0x489b98` 查表，返回桶内 +32 |
//! | Arc +16 | Mutex | `0x4586d0`、`0x489e50` 持锁释放已安装连接 |
//! | Arc +24 | 可空客户端，纳秒位于 Arc +32，空值为十亿 | `0x437faa`、`0x48e500` |
//!
//! **观测**。Global 表的桶为 32 字节地址和 72 字节 GameInfo。LAN 额外
//! 保存 16 字节时间。空处理器的首字为 0，已装入但尚未连上的处理器首字非零。
```

### `L28–L70`

```rust
//! ## 3. `process` 的一帧（arm64 逐条被调者，**观测**）
//!
//! ```text
//! let _probe = TimeProbe::new();            // 0x48a…，落尾 drop_in_place<time_probe::TimeProbe>
//! let mut guard = self.conn.lock().unwrap();   // Mutex::lock_contended ×2
//! if let Some(client) = &mut *guard {
//!     client.process();                     // 0x48a… → ServerBrokerRequestConnectionClient::process
//! }
//! for ev in … {                             // hash_one ×2 + insert / remove_entry ×2
//!     match ev { GameInfo if state == Setup => rooms.insert(addr, info),
//!                GameInfo | GameRemoved => rooms.remove(addr), _ => panic!() }
//! }
//! // TimeProbe::drop：耗时 > 5 ms 才打印（0.005 = 0x3f747ae147ae147b）
//! ```
//!
//! * `hashbrown::HashMap::insert` 与 `RawTable::remove_entry` **成对出现** ⇒ 表既增也删，
//!   与 `_scaffold::broker` 的 `GameInfo` / `GameRemoved` 两条事件一一对应
//!   （线上形状见 `docs/09-network.md` §4.2，非 Setup 的 GameInfo 也走删除分支）；
//! * `Instant::now` + `Instant::elapsed` + 常量 **`0.005`**（`0.179fa0`）⇒ `TimeProbe`
//!   的 5 ms 阈值：**这是原版留在里面的计时打印**，不是业务逻辑（**推断**：
//!   `TimeProbe` 是游戏自己的小类型，`drop_in_place<time_probe::TimeProbe>` 有符号）。
//!
//! ## 4. 与 LAN 那一路的分工（`docs/09-network.md` §4.2）
//!
//! | | LAN（`graphwar_lan_broadcaster_v6`） | Global（本模块） |
//! |---|---|---|
//! | 传输 | UDP + IPv6 组播 `ff02::1` | **TCP** + `u16` 大端帧（`graphwar_stream_buffer`） |
//! | 谁发 | 自己广播 | 连 **broker**，由它转发 |
//! | 表键 | **发送方** `SocketAddr`（广播里带 `address`） | **房间** `SocketAddr`（`GameInfo` 里带 `address`） |
//! | 过期 | 10 s（本地 TTL） | 非 Setup 的 `GameInfo` 或 `GameRemoved` 删除，断开清表。Windows 目录对提供端有单独 60 秒心跳窗口 |
//! | 线程 | 无（每帧跑在 `process` 里） | **有**：`start` 在分离线程中建连，写首帧后把连接交给 `process` |
//!
//! 两条路最终在 `IVBoxContainer::process`（`0x450c20`）里汇成同一张 9 字段表
//! （`docs/09-network.md` §5）。
//!
//! ## 5. 地址与线程生命周期
//!
//! * Linux `0x437cff` 在没有显式地址时调用 `0x4581d0`，读取目录、去掉首尾空白并解析
//!   `SocketAddr`。失败走 `0x43802a` 返回。显式地址直接跳到建连路径。见
//!   `tools/broker_address_oracle.py` 及 `docs/09-network.md` §4.2。
//! * `start` 放弃 `JoinHandle`（Android `0x48a020`）。连接线程写完首帧后安装共享连接并
//!   结束，后续读取由大厅线程的 `process` 驱动。Windows 提供端超时见 `docs/06-verification.md` §132。
//! * 线程晚于停止才完成时，只能写入它持有的旧 Arc，最后一次释放会关闭旧连接。
```

## Item & Inline Reverse-Engineering Comments

### `L85` — const DEFAULT_BROKER_URL: &str = crate::graphwar_backend::GLOBAL_SERVER_URL

```rust
/// Linux 0x4581e1、Android 0x48e168。仅在未指定地址时发起此 GET。
```

### `L88–L90` — const DEFAULT_BROKER_PORT: u16 = 42970

```rust
/// 原版 CLI 帮助文案中的默认示例 broker 端口（`--broker-address`，例如 `127.0.0.1:42970`）。
///
/// 档位：**观测**。
```

### `L93` — const FALLBACK_BROKER_ADDR: &str = crate::graphwar_backend::FALLBACK_SOCKET_ADDR

```rust
/// 旧 API 中的常量。此字面量只在事件订阅示例中出现，地址发现失败时直接返回。
```

### `L96–L98` — const BROKER_CONNECT_TIMEOUT_SECS: u64 = CONNECT_TIMEOUT_SECS

```rust
/// Broker 连接超时（秒），对齐三平台 `TcpStream::connect_timeout` 的 60 秒参数。
///
/// 档位：**逐位**。
```

### `L101–L102` — const DEFAULT_SYSTEM_NAME: &str = std::env::consts::OS

```rust
/// 原版首帧中的系统名。Windows 0x180185667..0x18018566e 写入 windows，
/// Linux 0x437e8e 之后写入 linux。
```

### `L105` — enum BrokerEndpoint

```rust
/// 根节点从命令行与环境选择来源，处理器只负责在连接线程中解析和建连。
```

### `L123` — enum BrokerFailure<'a>

```rust
// 原版 _print 的四个调用点。网络库错误仅留给复原端的本地测试接口。
```

### `L154–L156` — fn get_global_server_address(url: &str, diagnostics: &OnceLock<String>) -> Option<SocketAd...

```rust
/// Linux 0x4581d0..0x4585d8，Android 0x48e178 / 0x48e258，Windows 0x180185135 / 0x180185254。
/// 名称按用途推断。Linux 0x437d04 检查返回的地址，判别值 2 时线程结束。
/// URL 覆盖和额外的错误详情供测试使用。原版使用常量 DEFAULT_BROKER_URL。
```

### `L164` — `fn get_global_server_address(url: &str, diagnostics: &OnceLock<String>) -> Option<Socke...`

```rust
// 0x4583e5 → 0x502700，0x4583f0 → 0x92eaf0。报错保留 trim 之前的全文。
```

### `L181` — const MODULE_PATH: &str = "graphwarrust::graphwar_server_broker_handler"

```rust
/// 模块路径（`.symtab` 的 mangled 前缀）。档位：**观测**。
```

### `L184` — const TYPE_NAME: &str = "GraphwarServerBrokerHandler"

```rust
/// 类型名。档位：**观测**。
```

### `L187` — const BACKEND_OFFSET: usize = 0x228

```rust
/// 在 `GraphwarBackend` 里的偏移（`Option<…>` 的那个槽）。档位：**观测**（`docs/09-network.md` §4.2）。
```

### `L190` — const BUCKET_STRIDE: usize = 0x68

```rust
/// **观测**。Linux `0x4580c8` / `0x458168`、Android `0x489be4` / `0x489cb0`。
```

### `L193–L195` — const TIME_PROBE_THRESHOLD_SECS: f64 = 0.005

```rust
/// `TimeProbe` 的打印阈值（秒）。`0x3f747ae147ae147b` = `0.005`。
///
/// 档位：**逐位**（常量池 `0x179fa0`，`process` 里 `ldr d1,[x8,#0xfa0]`）。
```

### `L198` — const LOC_STOP: (&str, u32, u32) = ("src/graphwar_server_broker_handler.rs", 90, 52)

```rust
/// `stop` 的 `Location`（`Mutex::lock().unwrap()` 那一处）。档位：**观测**（唯一锚）。
```

### `L201` — const LOC_PROCESS: (&str, u32, u32) = ("src/graphwar_server_broker_handler.rs", 98, 105)

```rust
/// `process` 的展示锚（它共引用 4 个锚，x86 侧命中 3 个）。档位：**观测**。
```

### `L204` — const LOC_THREAD_BODY: (&str, u32, u32) = ("src/graphwar_server_broker_handler.rs", 60, 55...

```rust
/// 连接线程体的 `Location`（与 `server_broker_request_connection.rs:66:42` 在同一个函数里）。
```

### `L207–L209` — const FUNCTIONS: &[(&str, u64, usize, Option<u64>, Option<usize>)] = &[

```rust
/// 函数地址 / 尺寸表：(名字, arm64 vaddr, arm64 字节, x86 vaddr 或 `None`, x86 字节或 `None`)。
///
/// x86 字节数沿用相邻起点跨度，FDE 的排他上界单列于全局入口表。
```

### `L225` — struct BrokerTickSummary

```rust
/// 宿主侧轮询摘要，未写入原版处理器的两个字段。
```

### `L235` — struct GraphwarServerBrokerHandler

```rust
/// Linux / Android 均为 Arc 在前，房间表在后。后端清槽时按此顺序释放。
```

### `L258` — fn new() -> Self
- Scope: `impl GraphwarServerBrokerHandler`

```rust
/// Linux 0x4585e0 / Android 0x489d64。空连接和 RandomState 表只构造一次。
```

### `L270–L271` — fn start(
- Scope: `impl GraphwarServerBrokerHandler`

```rust
/// Linux 0x4587f0 / Android 0x489fa8。防重入在后端装槽处。
/// 原版捕获可选 SocketAddr 和 Arc。宿主另提供测试目录 URL、超时和错误接收端。
```

### `L291` — `impl GraphwarServerBrokerHandler > fn start(`

```rust
// 0x437ef8..0x437f67。写失败仍会走到加锁并安装连接。
```

### `L305` — fn stop(&mut self)
- Scope: `impl GraphwarServerBrokerHandler`

```rust
/// 0x45871b / 0x489e50。锁内取走连接，房间表由调用方随处理器一起释放。
```

### `L310` — fn get_game_info(&self, addr: &SocketAddr) -> Option<&GameInfo>
- Scope: `impl GraphwarServerBrokerHandler`

```rust
/// 0x458030 / 0x489b98。按房间地址查表，返回桶内的 GameInfo 引用。
```

### `L315` — fn get_room_snapshot(&self, addr: &SocketAddr) -> Option<RoomSnapshot>
- Scope: `impl GraphwarServerBrokerHandler`

```rust
/// 按房间地址查表并转换为 `LanVBoxCore` 消费的 [`RoomSnapshot`]。
```

### `L320` — fn get_all_games(&self) -> impl Iterator<Item = (&SocketAddr, &GameInfo)>
- Scope: `impl GraphwarServerBrokerHandler`

```rust
/// 大厅按表内原始迭代顺序遍历全部房间。
```

### `L325–L326` — fn get_games(&self) -> Vec<(SocketAddr, RoomSnapshot)>
- Scope: `impl GraphwarServerBrokerHandler`

```rust
/// 导出全部活跃房间快照列表（原始迭代顺序，无排序），直接对接
/// `LanVBoxHost::broker_rooms`。
```

### `L334` — fn apply_event(&mut self, text: &str) -> Option<Applied>
- Scope: `impl GraphwarServerBrokerHandler`

```rust
/// 供单条文本夹具使用。实时路径直接交付帧层解出的 GraphwarEvent。
```

### `L350–L351` — `impl GraphwarServerBrokerHandler > fn apply(&mut self, event: GraphwarEvent) -> Applied`

```rust
// Linux 0x458ce2..0x458cec 只接受 62 和 64，其他分支在原版 :129:22
// 触发断言。外部输入在宿主边界报告，避免终止 Godot。
```

### `L361` — fn process(&mut self) -> BrokerTickSummary
- Scope: `impl GraphwarServerBrokerHandler`

```rust
/// Linux 0x4589e1 / Android 0x48a150。取完这一批先释放连接锁，再更新房间表。
```

### `L393` — fn len(&self) -> usize
- Scope: `impl GraphwarServerBrokerHandler`

```rust
/// 表里有多少条（大厅要显示的条数）。
```

### `L398` — fn is_empty(&self) -> bool
- Scope: `impl GraphwarServerBrokerHandler`

```rust
/// 表是否为空。
```

### `L404` — fn function_named(

```rust
/// 按名字取 [`FUNCTIONS`] 的一行。
```

### `L433` — fn broker_address_selection_matches_linux_thread()
- Scope: `mod tests`

```rust
/// 夹具通过 Linux 0x437ce0 的真实解析路径生成，见 tools/broker_address_oracle.py。
```

### `L587` — `mod tests > fn original_tcp_batches_drive_the_live_decoder_and_table()`

```rust
// 原版夹具也含无法解码的 JSON，直接重放输入字节。
```

### `L624` — `mod tests > fn room_table_is_keyed_by_the_room_address_not_the_sender()`

```rust
// 同一房间地址再来一次 ⇒ 覆盖，条数不变
```

### `L630` — `mod tests > fn room_table_is_keyed_by_the_room_address_not_the_sender()`

```rust
// GameRemoved ⇒ 删
```

### `L636` — `mod tests > fn room_table_is_keyed_by_the_room_address_not_the_sender()`

```rust
// 删不存在的 ⇒ false
```
