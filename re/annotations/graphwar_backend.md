# Reverse-Engineering Annotations: `src/graphwar_backend.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_backend.rs`)
- **Current location**: `src/graphwar_backend.rs`
- **Migrated comment lines**: 598 full-line comments (361 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L43`

```rust
//! 原版 `graphwar_backend.rs` 的复原（**联机层**，不是广告——`docs/19-android.md` 更正过）。
//!
//! 证据口径与 `graphwar_client_connection_handler.rs` 相同：
//!
//! * **arm64 2.0.60 未 strip**：`lib/arm64-v8a/libgraphwarrust.so`，`.symtab` 直接给名字；
//!   本文件里的 arm64 地址 = ELF 虚地址。
//! * **x86 Steam 2026-08-28**。`Link::Unique` 来自 Location，`Link::Observed`
//!   来自同源路径实测。后者保留函数名同源推断的限制。
//! * 地址 = `objdump` 口径；Ghidra = `+0x100000`。
//!
//! # 这个模块是什么
//!
//! **后端总开关**：它自己不懂协议，只负责"把哪个子模块装上/拆掉"，以及每帧把活着的
//! 子模块挨个 `process()` 一遍。下列偏移由 Linux / Android 的实测入口和 64 位布局断言核对。
//!
//! ```text
//! +0x000  Option<GraphwarReplayPlayer>   播放器（空判别字 2）
//! +0x060  Option<GraphwarGameServer>             内嵌服务端（空判别字 4）
//! +0x0e0  String                         待发函数
//! +0x0f8  String                         当前房间名
//! +0x110  Option<GraphwarLanBroadcasterV6>       LAN(UDP IPv6 组播) 房间广播
//! +0x1d0  Rc<RefCell<GraphwarPlayerConfig>>
//! +0x1d8  Rc<RefCell<HashMap<u32, (String, Box<dyn FnMut(…)>)>>>
//! +0x1e0  Option<GraphwarGameClient>     客户端（内含 graphwar_client_connection_handler）
//! +0x220  Rc<RefCell<GraphwarModuleContainer>>
//! +0x228  Option<GraphwarServerBrokerHandler>   全局房间列表（TCP broker）
//! ```
//!
//! # 四个问题的答案（(b) 地址、(d) LAN vs Global）
//!
//! * **(b) 地址从哪来**：本模块有**两条起点**，都给出**已解析的 `SocketAddr`**：
//!   局域网/本机 = `SocketAddr::V6(::1, server_port)` 在栈上逐字段拼出来；
//!   全局/直连 = 调用方传进来的 `&SocketAddr`，它是 `SocketAddr::from_str` 的结果
//!   （⇒ **只认 IP 字面量**，IPv6 要写 `[::1]:35245`，**域名不行**——`from_str` 不做 DNS）。
//!   全局地址的文本来自 `https://graphwar.com/graphwar_II_ip.txt`。
//! * **(d) LAN 与 Global**：不是"二选一 bool"，而是**两个独立的 `Option` 字段**，
//!   由房主同时/分别装上：`start_lan_broadcaster()` 装 `+0x110`，
//!   `start_server_broker_handler()` 装 `+0x228`。"看哪一路"是大厅控件的事
//!   （`GraphwarLanVBox` 的 `show_global`），不是本模块的事；本模块只保证
//!   两路各自的 `get_game_info()` 都能被大厅取走（`IVBoxContainer::process`
//!   在 arm64 `0x450c20` 里两个都调）。
//!
//! ⚠️ 按 `AGENTS.md` §0.2：本文件的 `cargo test` 是**回归保护，不是复原证据**。
```

### `L1602–L1606`

```rust
//! 槽位与客户端生命周期。服务端线程和通道见 tests/server_lifetime_truth.rs。
//!
//! **期望值来源**：全部来自 arm64 反汇编里读出来的**分支条件与调用点顺序**
//! （`llvm-objdump -d --start-address=0x406b4c --stop-address=0x406d3c <arm64 so>`），
//! **不来自**我方实现的输出（AGENTS.md §0.5）。
```

### `L1779–L1784`

```rust
//! T106：**527 分母之外**的 5 条 `graphwar_backend` 源码函数。
//!
//! **期望值来源**：全部来自 Android 2.0.60 **arm64** 反汇编的具体指令
//! （`llvm-objdump -d --start-address=<vaddr> --stop-address=<vaddr+size>
//! `.reference/steam/android-2.0.60/libgraphwarrust.so``），**不来自**我方实现的输出
//! （AGENTS.md §0.5）。x86 侧这些函数没有 `panic::Location` 锚 ⇒ 档位只能到 **观测**。
```

## Item & Inline Reverse-Engineering Comments

### `L47` — const MODULE: &str = "graphwar_backend"

```rust
/// 原版模块名。
```

### `L50` — const SOURCE_FILE: &str = "src/graphwar_backend.rs"

```rust
/// 源文件名（`.data.rel.ro` 里 12 条 `panic::Location` 指向它，arm64 `0x18a47c`）。
```

### `L53–L55`

```rust
// ---------------------------------------------------------------------------
// 0. 函数表
// ---------------------------------------------------------------------------
```

### `L57` — struct Func

```rust
/// 一个已归属的函数（与本 crate 另一个模块同构，避免两套 `Link`）。
```

### `L67–L75` — const FUNCTIONS: &[Func] = &[

```rust
/// 本模块的 **18 个方法**（`docs/07` 记的"15 个方法名"是早先只数到 `impl` 列表的前半段；
/// arm64 `.symtab` 里 `graphwar_backend` 下的 `FUNC` 是这 18 个，另加 3 个
/// `.llvm.*` 的重复实例化与若干 `drop_in_place` 胶水）。
///
/// x86 的原始 Location 锚定情况（`fixtures/name_to_addr.tsv`）。无唯一锚的实测入口另列于表中。
///
/// | 有唯一锚 | 歧义 | 未知（不引用 Location） |
/// |---|---|---|
/// | `process` 79:51、`start_client_to_replay` 173:37/173:99、`subscribe_to_event` 344:28、`resubscribe_to_events` 350:70 | `new`、`start_client_to_local_server`、`start_client_to_remote_server`、`subscribe_to_event_with_id` | 其余 10 个 |
```

### `L81`

```rust
// button_pressed 的唯一 Location 落在 graphwar_game_client.rs:186（内联），故本文件里无锚。
```

### `L98–L103` — const LOCATIONS: &[(u32, u32)] = &[

```rust
/// 本模块在 `.data.rel.ro` 里的全部 12 条 `panic::Location`。
///
/// `process` 占了 7 条（79/86/87/88/90/92/93）——因为它在同一屏里连续做 4 次
/// `get_module()` + `borrow_mut()`，每一处都可能 panic。其余 5 条在
/// `start_client_to_replay`（173×2）、`subscribe_to_event`（344）、
/// `resubscribe_to_events`（350）、`subscribe_to_event_with_id`（359）。
```

### `L119–L121`

```rust
// ---------------------------------------------------------------------------
// 1. 结构体布局
// ---------------------------------------------------------------------------
```

### `L123–L126` — struct BackendField

```rust
/// `GraphwarBackend` 的字段偏移（arm64 观测）。
///
/// 夹逼来源：`new`（只写）、`process`（读 4 个子对象）、`start_client_to_local_server`
/// （读 `+0x60` 当守卫）、`start_client_to_remote_server`（写 `+0x1e0`）。
```

### `L130–L138` — const MODE: usize = 0x00
- Scope: `impl BackendField`

```rust
/// `u64`：**回放播放器槽的判别字**（槽本体 `+0x00..0x60`）。
///
/// T103 定死（此前只写"模式/标记，2 的语义未知"）：
/// * `stop_client` 收尾 `0x406bd4 ldr x8,[x19]` / `cmp x8,#2` / `b.eq` ⇒ **2 = 槽空**，
///   `0x406be8 str x8(=2),[x19]` 把槽清成"空"；
/// * `stop_client` 中间 `0x406be0 bl drop_in_place<GraphwarReplayPlayer>`（实参 = `self+0x00`）
///   ⇒ `+0x00` 起就是播放器对象本体，判别字与对象首字段共址；
/// * `process` 里 `cmp x8,#2`（arm64 `0x407f20`）决定要不要跑 `ReplayPlayer::process`
///   = **同一个判据**（槽空就跳过），不是另一个"MODE"语义。
```

### `L140–L149` — const STATE: usize = 0x60
- Scope: `impl BackendField`

```rust
/// `+0x60`：**内联 `GraphwarGameServer` 槽的判别字**（槽本体 `+0x60..0xe0`，0x80 字节）。
///
/// ⚠️ **T103 更正**：旧注释把它叫 `STATE`（"`start_client_to_local_server` 的入口守卫，4 的语义未知"）。
/// 本轮由三个写点定死它是 server 槽的判别字、**4 = 槽空**：
/// * `stop_server` `0x406c1c ldr x8,[x19,#0x60]!` + `cmp x8,#4` ⇒ 空就直接返回；
///   `0x406c48 str x8(=4),[x19]` 清空；`0x406c40 bl drop_in_place<GraphwarGameServer>`（实参 `self+0x60`）；
/// * `start_server` `0x406c9c` 同一处 pre-index 读判别字、`0x406cc8` drop 旧 server、
///   `0x406ccc`–`0x406ce8` 把 **0x80 字节**整块写进 `self+0x60`（四组 `stp q`，含判别字本身）；
/// * `setup_level` `0x406b4c ldr x8,[x0,#0x60]!` + `cmp x8,#4` ⇒ 没有 server 就返回。
/// ⇒ 一个字段被 0x80 字节对象覆盖 ⇒ 它**在对象内部**，只能是枚举判别字。
```

### `L151–L152` — const LAN_BROADCASTER: usize = 0x110
- Scope: `impl BackendField`

```rust
/// LAN 广播者**内联**在这里（`process` 里 `add x0,x22,#0x110` 后直接调
/// `GraphwarLanBroadcasterV::process`）。
```

### `L154–L155` — const SHARED: usize = 0x1d0
- Scope: `impl BackendField`

```rust
/// `Rc<RefCell<...>>`：交给 `GraphwarGameClient::new` 的那个共享句柄
/// （`0x40787c ldr x9,[x19,#0x1d0]` + 强计数 +1 ⇒ 是 `Rc`/`Arc`）。
```

### `L157` — const CLIENT: usize = 0x1e0
- Scope: `impl BackendField`

```rust
/// `Option<GraphwarGameClient>`（内联）。
```

### `L159` — const MODULES: usize = 0x220
- Scope: `impl BackendField`

```rust
/// `Rc<RefCell<GraphwarModuleContainer>>`（`process` 里 4 次 `get_module` 都从它取）。
```

### `L161` — const BROKER: usize = 0x228
- Scope: `impl BackendField`

```rust
/// `Option<GraphwarServerBrokerHandler>`（内联）。
```

### `L163–L166` — const BROKER_SLOT_SIZE: usize = 0x38
- Scope: `impl BackendField`

```rust
/// `+0x228..+0x260` = `GraphwarServerBrokerHandler` 本体 **0x38 = 56 字节**（内联，不是堆对象）。
/// 真值：`start_server_broker_handler` `0x407800`–`0x40781c`（3 条 `ldur q` + 1 条 `ldr x9`，
/// 从 `sp+0x8` 拷 0x38 字节到 `self+0x228`）；`GraphwarBackend::new` `0x407e14`/`0x407e24`/`0x407e28`
/// 写的是同一段（`stp q0,q1` + `str q0,[x8,#0x20]` + `str x9,[x21,#0x258]`）。
```

### `L168–L171` — const BROKER_MAP: usize = 0x230
- Scope: `impl BackendField`

```rust
/// `+0x230`（**broker handler 对象内 `+0x8`**）：那个 `HashMap` 的 hashbrown 表。
/// `stop_server_broker_handler` `0x407540`/`0x407560` 的 `add x0,x19,#0x230` + `bl RawTable::drop`。
/// 对象布局 ⇒ `+0x228` 一个 8 字节指针（Arc 指针）+ 48 字节 `HashMap`
/// （hashbrown `RawTable` 32 + `RandomState` 16 = 48）。
```

### `L173–L174` — const LAN_TABLE: usize = 0x188
- Scope: `impl BackendField`

```rust
/// `+0x188`（**LAN 广播者对象内 `+0x78`**）：hashbrown 表。
/// `stop_lan_broadcaster` 的 `0x4070a4 add x0,x19,#0x188` + `0x4070a8 bl RawTable::drop` 就是它。
```

### `L176–L179` — const LAN_FD: usize = 0x1c8
- Scope: `impl BackendField`

```rust
/// `+0x1c8`（**LAN 广播者对象内 `+0xb8`**）：原始 socket fd（`i32`）。
/// 三处指令定死：`GraphwarLanBroadcasterV6::new` arm64 `0x3de0f0 str w8(=-1),[x19,#0xb8]` 写初值 −1；
/// `stop_lan_broadcaster` `0x40708c ldr w0,[x19,#0x1c8]` / `0x407090 cmn w0,#0x1`（−1 就不 close）/
/// `0x407098 bl close@plt` / `0x4070a0 str w8(=-1),[x19,#0x1c8]`（关完立刻写回 −1）。
```

### `L181–L183` — const LAN_SLOT_SIZE: usize = 0xc0
- Scope: `impl BackendField`

```rust
/// `+0x110..+0x1d0` = `GraphwarLanBroadcasterV6` 本体 **0xC0 = 192 字节**（内联，不是堆对象）。
/// 真值：`start_lan_broadcaster` `0x407258`–`0x407284` 共 6 组 `ldp q/stp q`，
/// 把栈上 `sp+0x00..sp+0xc0` 整块搬到 `self+0x110..self+0x1d0`。
```

### `L185–L186` — const CLIP_CHECKPOINTS: usize = 0x48
- Scope: `impl BackendField`

```rust
/// `+0x48` / `+0x50`（**内联回放播放器对象内**）：clip 检查点表的 `(ptr, len)`。
/// 见 [`GraphwarBackend::replay`] 与 [`GraphwarBackend::get_next_clip_checkpoint`]。
```

### `L190–L194` — const DEFAULT_ROOM_NAME: &str = "Graphwar Game"

```rust
/// 房间名默认值（13 字节）。
///
/// 真值：`new` 里 `mov w0,#0xd` 分配 13 字节后从 `.rodata` 拷 `"Graphwar Game"`
/// （arm64 `0x19ca23`，`ldr x9` + `ldur x8,[x8,#5]` = 8+5 字节）。与抓包
/// `{"room_name":"Graphwar Game"}` 一致。
```

### `L197–L205` — const LOCAL_SERVER_IP: [u8; 16] = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1]

```rust
/// 本机（局域网）服务器地址的 IP 部分：`::1`。
///
/// 真值：`start_client_to_local_server` 在栈上拼 `SocketAddr`——先 `strh #1`
/// （枚举变体 1 = `V6`），再 `stur q0,[sp,#0xc]` 写入从 arm64 `0x197680` 取出的
/// **16 字节全零+末尾 1**（即 `::1`），`flowinfo`/`scope_id` 清 0，端口写 `strh w1`
/// （`get_server_port()` 的返回值）。
///
/// ⇒ **本机联机走 IPv6 环回，不是 `127.0.0.1`**。这与抓包里
/// `"address":"[::1]:35245"` 完全一致（`docs/09` §1.1）。
```

### `L208` — const SOCKET_ADDR_V6: u16 = 1

```rust
/// `SocketAddr` 枚举里 `V6` 的判别值（`strh #1`）。
```

### `L211–L216` — const LAN_MULTICAST: &str = "ff02::1"

```rust
/// LAN 广播用的 IPv6 组播组 `ff02::1`（链路本地 all-nodes）。
///
/// 真值：`GraphwarLanBroadcasterV::set_room_info` 与 `::start` 都调
/// `IpAddr::from_str`（arm64 `0x3ddf08` / `0x3de1c4`），参数字面量在
/// `0x19be2b`：`"::1"`（3 字节）+ `"ff02::1"` 紧邻。与 `docs/09` §6.6.3 的实测
/// （客户端在 LAN 大厅绑 `UDP 0.0.0.0:42968`，往 `ff02::1%lo:42968` 能灌进去）一致。
```

### `L219` — const LAN_LOOPBACK: &str = "::1"

```rust
/// LAN 广播者的本地地址常量 `::1`（同上，3 字节）。
```

### `L222–L226` — const GLOBAL_SERVER_URL: &str = "https://graphwar.com/graphwar_II_ip.txt"

```rust
/// 全局服务器地址的文本来源（39 字节）。
///
/// 真值：一个 `thread::spawn` 闭包（arm64 `0x48e130`）里
/// `mov w1,#0x27`（= 39）后 `bl reqwest::blocking::get`；失败走
/// `"Failed to get global server address."`（36 字节，日志）。见 `docs/09-network.md` §4.2。
```

### `L229` — const LOCAL_IP_CACHE: &str = "user://local_ip.config"

```rust
/// `GraphwarSetupControl::process` 为本机 IP 查询写入的崩溃标志，见 docs/10-campaign.md §2.3。
```

### `L232–L234` — const FALLBACK_SOCKET_ADDR: &str = "127.0.0.1:8080"

```rust
/// 保留旧常量名。Android 0x487fe8 / 0x4880e0 位于
/// GraphwarEventHandler::subscribe_to_event (0x486bc8) 的示例事件分支。
/// Linux 0x437d04 发现目录解析失败后直接结束工作线程。
```

### `L237` — const MSG_NO_GLOBAL_ADDR: &str = "Failed to get global server address."

```rust
/// 全局地址取不到时的日志文案（36 字节，arm64 `0x1a06f4`）。
```

### `L240–L242`

```rust
// ---------------------------------------------------------------------------
// 2. process()：每帧装配顺序（纯判定）
// ---------------------------------------------------------------------------
```

### `L244` — enum ProcessStep

```rust
/// `process()` 一帧里会对哪个子对象做什么。
```

### `L247` — `enum ProcessStep`

```rust
/// `GraphwarReplayPlayer::process` 仅在播放器槽非空时运行。
```

### `L249` — `enum ProcessStep`

```rust
/// `GraphwarGameClient::process(&mut self+0x1e0)`。
```

### `L251` — `enum ProcessStep`

```rust
/// `GraphwarLanBroadcasterV::set_room_info(...)`——房主时把房间信息刷进广播。
```

### `L253` — `enum ProcessStep`

```rust
/// `GraphwarLanBroadcasterV::process(&mut self+0x110)`。
```

### `L255` — `enum ProcessStep`

```rust
/// `GraphwarServerBrokerHandler::process(&mut self+0x228)`（尾调用）。
```

### `L259–L278` — fn process_steps(

```rust
/// 算出这一帧要做哪些事、按什么顺序。
///
/// 真二进制（arm64 `0x407ef0`）的结构就是这 5 步，顺序固定：
///
/// ```text
/// if client.is_some() {                      // 0x407f18 ldr x8,[x0,#0x1e0]; cbz
///     if mode != 2 { ReplayPlayer::process } // 0x407f20 cmp x8,#2; b.eq 跳过
///     GameClient::process                    // 0x407f38
/// }
/// if lan.is_some() {                         // 0x407f48 cmp x8,#-0x8000…
///     if backend.state != 4 && client.is_some() && lan_ready {   // 0x407f54 cmp x8,#4 / 0x407f60 cbz
///         if let Some(port) = server_port() { set_room_info(...) }
///     }
///     LanBroadcaster::process                // 0x408224
/// }
/// if broker.is_some() { Broker::process }    // 0x40822c -> 尾调用 0x48a078
/// ```
///
/// 0x407f50 的预索引先将 x25 推到 +0x60，故 0x407f5c 的 +0x180
/// 就是后端 +0x1e0 的客户端槽。lan_ready 另概括 Setup 和端口就绪。
```

### `L306–L308`

```rust
// ---------------------------------------------------------------------------
// 3. 上层怎么选：三个"造客户端"入口 + 两个"造服务端/广播"入口
// ---------------------------------------------------------------------------
```

### `L310` — enum ClientTarget

```rust
/// 造客户端的三条路（都是 `GraphwarGameClient::new` + `::connect` 的组合）。
```

### `L313` — `enum ClientTarget`

```rust
/// `start_client_to_local_server`：连本机 `::1:<server_port>`。
```

### `L315–L316` — `enum ClientTarget`

```rust
/// `start_client_to_remote_server(&SocketAddr)`：连一个**已经解析好**的地址
/// （LAN 列表里点某一行，或全局服务器）。
```

### `L318` — `enum ClientTarget`

```rust
/// `start_client_to_replay`：回放，不需要 socket。
```

### `L323` — fn opens_socket(self) -> bool
- Scope: `impl ClientTarget`

```rust
/// 这条路要不要真的建 TCP。
```

### `L328` — fn address_source(self) -> &'static str
- Scope: `impl ClientTarget`

```rust
/// 地址从哪来（给"自己写客户端"的人看的一行说明）。
```

### `L338–L348` — fn local_client_allowed(backend_state: u64, server_port: Option<u16>) -> bool

```rust
/// `start_client_to_local_server` 的入口守卫：`self+0x60 == 4` 直接返回
/// （arm64 `0x407864`）。以及 `get_server_port()` 为 `None` 时也返回
/// （`0x407870 tbz w0,#0`）。
///
/// ⇒ 本机联机**必须先起服务端**；端口是现取的，不是常量。
///
/// ⚠️ **T103 更正第一个实参的名字**：`+0x60` 不是抽象的"state"，它是**内联
/// `GraphwarGameServer` 槽的判别字**、`4 = 槽空`（三个写点见 [`BackendField::STATE`]）。
/// ⇒ 这条守卫的真实语义是"**本机联机要求后端里已经有一个 server**"，
/// 与 `setup_level`/`stop_server` 用的是**同一个字段同一个值**。
/// 参数名保留 `backend_state` 只为不改调用方；语义按上面这条读。
```

### `L353–L357` — enum HostChannel

```rust
/// 两条"房主"路：装 LAN 广播 / 装 broker。
///
/// 它们**互不排斥**——`GraphwarRootNode::process_button_pressed`（arm64 `0x3a6d48`）
/// 在同一个分支里连续调 `start_lan_broadcaster` + `start_server_broker_handler`
/// （`0x3a79e8` / `0x3a7a28`，另有 4 组重复点），说明原版"开房"就是两路一起挂。
```

### `L360` — `enum HostChannel`

```rust
/// `+0x110`：UDP IPv6 组播，给**同一个局域网**看。
```

### `L362` — `enum HostChannel`

```rust
/// `+0x228`：TCP 到 broker，给**互联网**看。
```

### `L374` — fn transport(self) -> &'static str
- Scope: `impl HostChannel`

```rust
/// 传输层（`docs/09` §1.1 / §6.2 已实测）。
```

### `L383–L385`

```rust
// ---------------------------------------------------------------------------
// 4. 自检
// ---------------------------------------------------------------------------
```

### `L387–L424`

```rust
// ---------------------------------------------------------------------------
// 5. 回放会话：`start_client_to_replay` / `resubscribe_to_events` /
//    `subscribe_to_event_with_id`（T95 落码）
// ---------------------------------------------------------------------------
//
// 〔观测〕`subscribe_to_event_with_id` 缺函数本体的项目 Location。
// 0x514ca5 和 0x514e52 的入口实参、代理安装和多次派发见
// tools/backend_subscription_oracle.py 与 tools/drawer_callbacks.py。
// Android 0x407580 与 Mac 双架构的具名方法引用同构代理表。
// 〔推断〕Rust 借用写法。返回 bool 用于观察是否安装，原始返回类型未定。
//
// ## 三个 x86 vaddr 与 FDE
//
// | 函数 | x86 vaddr / FDE | arm64 vaddr / size | 名字来源 |
// |---|---|---|---|
// | `resubscribe_to_events` | **`0x514d80`** / `0x112` | `0x407114` / `0x10c` | v2 唯一锚（硬） |
// | `start_client_to_replay` | **`0x514f20`** / `0x213` | `0x4072b0` / `0x1ac` | v2 唯一锚（硬） |
// | `subscribe_to_event_with_id` | **`0x515320`** / `0xc9` | `0x407580` / `0x108` | 实测调用与具名回调（观测） |
//
// ## `resubscribe_to_events`（x86 `0x514d80`）：逐条重订阅
//
// ```text
// 0x514d8b  mov    rdx, [rdi+0x1d8]      ; 订阅登记表 = Rc<RefCell<HashMap<…>>>
// 0x514d92  mov    rax, [rdx+0x10]       ; RefCell 借用标记（0x7fff… 上限判 panic）
// 0x514dac  inc    rax                  ; borrow()
// 0x514db3  mov    r15, [rdx+0x18]       ; hashbrown 表的数据区
// 0x514dbb  mov    r12, [rdx+0x30]       ; 元素条数
// 0x514dc8  pmovmskb eax, xmm0          ; ← 控制字节扫描（hashbrown 迭代）
// 0x514e18  tzcnt  ecx, eax             ; 取下一个有效桶
// 0x514e2e  mov    rsi, [rbx+0x1e0]      ; Option<GraphwarGameClient>（+0x1e0，内联）
// 0x514e38  cmovne rsi, rbp             ; non-null ⇒ &mut self.client（rbp = rbx+0x1e0）
// 0x514e43  mov    rdx, [r15+r8-0x20]    ; 登记项里的 (ptr, len)
// 0x514e48  mov    rcx, [r15+r8-0x18]
// 0x514e4d  mov    r8d, [r15+r8-0x30]    ; 键 = 事件 id（u32）
// 0x514e52  call   0x515320              ; = subscribe_to_event_with_id
// ```
// arm64 同一段用 `cmge v0.8b` + `and #0x8080…` + `rbit/clz` 扫控制字节
// （`0x407164`..`0x4071a4`），语义相同 ⇒ **迭代的是 hashbrown 表，不是 Vec**。
```

### `L442–L443` — type Subscription = (String, Box<dyn FnMut(&GraphwarEvent)>)

```rust
/// 〔观测〕0x514bf2..0x514c23、0x514e18..0x514e52 和 0x5154bb..0x5154c9。
/// 48 字节桶，键 +0、拥有的名字 +8、回调的环境指针和虚表 +32/+40。
```

### `L447–L448` — struct GraphwarBackend

```rust
/// Linux 0x515b6b 和四条启停路径所见的内联槽。宿主诊断追加在 +0x260 起，
/// 不参与原版偏移约束。Rust 编译器的 Option niche 编码不视为跨版本 ABI。
```

### `L451–L452` — `struct GraphwarBackend`

```rust
/// `+0x00..0x60`。0x514fe8、0x515041、0x515de3 比较首字与 2。
/// 〔推断〕外层 Option 复用播放器游标的空余判别值。
```

### `L454` — `struct GraphwarBackend`

```rust
/// +0x60。0x5147b0 读 4 判空，0x5148a0 在 start 之后搬入整个 128 B。
```

### `L456` — `struct GraphwarBackend`

```rust
/// +0xe0。0x3a5570 覆盖 String，0x514a96 在 fire 时复制当时的原文。
```

### `L458` — `struct GraphwarBackend`

```rust
/// +0xf8。0x515b6b 初始化，0x51574b 在本地连接后重写。
```

### `L460` — `struct GraphwarBackend`

```rust
/// `+0x110` 内联广播器。ELF 长 0xc0，Windows x64 长 0xc8，以下各槽在 PE 顺延 8 字节。
```

### `L462` — `struct GraphwarBackend`

```rust
/// +0x1d0。新客户端把它传给槽 3，换局时释放上一份强引用。
```

### `L464` — `struct GraphwarBackend`

```rust
/// +0x1d8。每个活跃转发器都持有表的强引用。
```

### `L466` — `struct GraphwarBackend`

```rust
/// +0x1e0。内联 72 字节，事件处理器 +8、模块表 +64。
```

### `L468` — `struct GraphwarBackend`

```rust
/// `+0x228`：**内联 `GraphwarServerBrokerHandler`**（0x38 字节，空时首字为 0）。
```

### `L470` — `struct GraphwarBackend`

```rust
/// `start_client_to_replay` 造出来的 `SocketAddr`（`([::1], 端口)`；见 [`REPLAY_CLIENT_ADDR`]）。
```

### `L473` — `struct GraphwarBackend`

```rust
/// 宿主诊断在原版槽之外。房间表和 TCP 状态只在 broker 槽里。
```

### `L477` — struct BackendNetworkTickSummary

```rust
/// 单帧 [`GraphwarBackend::process_live_network`] / [`GraphwarBackend::process_live_network_at`] 的网络层摘要。
```

### `L480` — `struct BackendNetworkTickSummary`

```rust
/// 若本帧存在活体局域网广播器，为其单帧 UDP 收发/TTL/广播摘要。
```

### `L482` — `struct BackendNetworkTickSummary`

```rust
/// 若本帧存在活体全局 Broker 处理器，为其单帧 TCP 轮询摘要。
```

### `L486–L497` — const REPLAY_CLIENT_ADDR: ([u8; 16], u16) = ([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,...

```rust
/// `start_client_to_replay` 造的那个 `SocketAddr`：**`[::1]:0`**。
///
/// 逐指令（x86）：
/// ```text
/// 0x514f2c movups xmm0,[0x19d440]     ; 16 字节 = 00…01（::1）
/// 0x514f33 movups [rsp+0x54],xmm0
/// 0x514f38 mov    qword [rsp+0x64],0  ; 把 port/flowinfo 一起清 0 ⇒ 端口 = 0
/// 0x514f41 mov    word [rsp+0x6c],0   ; scope_id = 0
/// 0x514f48 mov    word [rsp+0x50],1   ; SocketAddr 枚举判别 1 = V6
/// ```
/// ⇒ 回放会话**不建 TCP**（与 `ClientTarget::Replay::opens_socket() == false` 一致），
/// 地址只是个占位；端口 0 不是我方猜的，是 `qword 0` 覆盖出来的。
```

### `L500` — enum ReplayStartStep

```rust
/// `start_client_to_replay` 的装配步骤（顺序 = 反汇编里的调用点顺序，**不是**我方排的）。
```

### `L503–L504` — `enum ReplayStartStep`

```rust
/// `GraphwarGameClient::new`（x86 `0x517690` / arm64 `0x409c70`，经槽 `0x9bc458` 间接调用）：
/// 实参 = `self+0x1d0` 的共享句柄（先 `inc`）+ `[::1]:0` 的 `SocketAddr`。
```

### `L506` — `enum ReplayStartStep`

```rust
/// `GraphwarReplayPlayer::new`（x86 `0x3d6d70` / arm64 `0x3d9878`）。
```

### `L508` — `enum ReplayStartStep`

```rust
/// `0x514fe8` 在客户端安装后检查旧播放器，非空时于 `0x514ff0` 析构。
```

### `L510` — `enum ReplayStartStep`

```rust
/// 装新客户端：先 `drop_in_place<GraphwarGameClient>`（`0x514fb3`），再整块搬 0x50 字节进去。
```

### `L512` — `enum ReplayStartStep`

```rust
/// 装新播放器：整块搬 0x60 字节（`0x514ff5`..`0x515036`，5 个 `movups`）。
```

### `L514` — `enum ReplayStartStep`

```rust
/// `resubscribe_to_events`（`0x51503c call 0x514d80`）。
```

### `L516` — `enum ReplayStartStep`

```rust
/// `GraphwarReplayPlayer::go_to_next_checkpoint`（`0x515052 call 0x3d68b0`，实参 = self 与 client 槽）。
```

### `L520–L523` — const PLAYER_SLOT_EMPTY: u32 = 2

```rust
/// 槽空的判别字（`+0x00` 回放播放器槽 = `2`、`+0x60` 服务器槽 = `4`）。
///
/// 值来自指令立即数（`0x406be8 mov w8,#0x2` / `0x406c48 mov w8,#0x4`），
/// 不是猜的；`==2`/`==4` 的比较点见 [`BackendField::MODE`] / [`BackendField::STATE`]。
```

### `L527–L535` — const LAN_SLOT_EMPTY: u64 = 0x8000_0000_0000_0001

```rust
/// LAN 广播者槽（`+0x110`）的**空**编码：`0x8000_0000_0000_0001`。
///
/// 三个写点/读点（arm64，全在 T106 本轮读到的指令里）：
/// * `GraphwarBackend::new` `0x407e10 mov x9,#-0x7fffffffffffffff` + `0x407e1c str x9,[x21,#0x110]`
///   ⇒ **初值就是这个值**（⇒ 它是"空"的编码，不是构造出来的对象）；
/// * `stop_lan_broadcaster` `0x407080`/`0x407084`（`cmp x20,x21` / `b.eq` 早退）与 `0x4070cc`（写回）；
/// * `start_lan_broadcaster` `0x407234`/`0x407238`/`0x40723c`（`cmp x8,x9` / `b.ne` 早退）。
///
/// [推断] 外层 Option 复用内层 Option<GameInfo> 的 String 容量空余编码。
```

### `L538–L541` — const LAN_FD_CLOSED: i32 = -1

```rust
/// LAN 广播者 socket fd 的"未打开"值（`i32` 的 −1）。
///
/// `GraphwarLanBroadcasterV6::new` arm64 `0x3de0f0 str w8(=-1),[x19,#0xb8]` 写它；
/// `stop_lan_broadcaster` `0x407090 cmn w0,#0x1` 用它判"要不要 close"。
```

### `L544` — enum StopClientStep

```rust
/// `stop_client`（arm64 `0x406ba4` / 104 B）的步骤。
```

### `L547` — `enum StopClientStep`

```rust
/// `GraphwarGameClient::disconnect`（`0x406bc0 bl 0x4087fc`）。
```

### `L549` — `enum StopClientStep`

```rust
/// `drop_in_place<GraphwarGameClient>`（`0x406bc8 bl 0x417758`）。
```

### `L551` — `enum StopClientStep`

```rust
/// `drop_in_place<GraphwarReplayPlayer>`（`0x406be0 bl 0x417b84`，实参 `self+0x00`）。
```

### `L556–L567` — fn classify_button(name: &str) -> CommandAction
- Scope: `impl GraphwarBackend`

```rust
/// `0x514a10` 的纯逻辑等价：`(name) -> 动作`。
///
/// 判据全部是**指令立即数**（见 graphwar_game_client 模块文档 §2）：
///
/// * `name == "start_game"`（len 10）→ [`CommandAction::Queue`]`(Event::GameStartRequest)`；
///   二进制里写进去的 tag 是 `0x800000000000001f`，低位 `0x1f` = 31 =
///   `GameStartRequest`（`docs/07` §7.2 第 31 行）。
/// * `name == "fire"`（len 4）→ [`CommandAction::FireRequest`]。
/// * 其它一律 [`CommandAction::Ignored`]。
///
/// ⚠️ 二进制是**先比长度再比字节**，本函数用 `&str` 比较得到同一张真值表；
/// 测试同时钉住长度与字节两个层面。
```

### `L597` — fn new(player_config: Rc<RefCell<GraphwarPlayerConfig>>) -> Self
- Scope: `impl GraphwarBackend`

```rust
/// Linux 0x515b30，Android 0x407d08。原版收下已有的配置强引用。
```

### `L615` — fn subscription_names(&self) -> Vec<(u32, String)>
- Scope: `impl GraphwarBackend`

```rust
/// 仅供观察。表的实际迭代顺序由 RandomState 决定。
```

### `L627–L654` — fn subscribe_to_event(
- Scope: `impl GraphwarBackend`

```rust
/// `subscribe_to_event` —— **原版 arm64 `0x406e80` / 488 字节**（x86 **`0x514b40`** / FDE `0x1d7`）。
///
/// 逐指令（arm64 `0x406e80..0x407000` 主路径；`0x407000` 之后是 panic/cleanup 垫片）：
///
/// ```text
/// 0x406eb4  adrp x8,0x8b4000 / 0x406eb8 add x8,x8,#0x378   ; x8 = 0x8b4378：**全局原子计数器**
/// 0x406ebc  ldxr w22,[x8] / 0x406ec0 add w9,w22,#1 / 0x406ec4 stxr
///                                                          ; **返回旧值**（fetch_add）⇒ 本次订阅 id
/// 0x406ecc  ldr x19,[x23,#0x1d8]                            ; 订阅登记表 = Rc<RefCell<HashMap<…>>>
/// 0x406ed0  ldr x8,[x19,#0x10] / 0x406ed4 cbnz 0x406ff4     ; RefCell 借用标记 ≠ 0 ⇒ 走
///                                                            ;   panic_already_borrowed（0x406ffc，Location 0x8526f8）
/// 0x406edc  str x8(=-1),[x19,#0x10]                          ; borrow_mut
/// 0x406ee0  tbz x20,#0x3f  / 0x406f0c bl __rust_alloc        ; Box<[u8]>：alloc(len, align 1)
/// 0x406f20  bl memcpy                                        ;   把 &str 拷进去
/// 0x406f2c  stp x20,x26,[sp,#0x28] / a903e7f4 / f90027f8     ; 表项 = (name len, name ptr, x25, x24)
/// 0x406f48  bl HashMap::insert(table+0x18, id, &entry)       ; 键 = 上面那个 id
/// 0x406f4c..0x406f90  drop 旧值（含一次经 vtable 的 `blr x8` + `__rust_dealloc`）
/// 0x406f94..0x406fac  恢复 borrow
/// 0x406fb0  ldr x8,[x23,#0x1e0] / 0x406fcc csel x1,xzr,x9,eq  ; x1 = Option<&mut client>（槽空则 null）
/// 0x406fc4  mov w4,w22                                       ; 第 5 个实参 = id
/// 0x406fd0  bl 0x407580                                      ; **subscribe_to_event_with_id**(subscriptions, client, name, id)
/// 0x406fd0 之后直接 epilogue，原始返回类型未定。
/// ```
///
/// ⇒ 语义：**给这条事件分配 id（全局计数器自增）→ 登记进 `+0x1d8` 的表 → 转给
/// [`Self::subscribe_to_event_with_id`] 去真正订到 handler 上**。
///
/// 在没有客户端时，登记仍然成功。返回值只供调用方检查是否立即装入转发器。
```

### `L672–L673` — fn setup_level(
- Scope: `impl GraphwarBackend`

```rust
/// 〔观测〕Linux 0x5147b0、Android 0x406b4c。先查 server 和 client，
/// 在内联的客户端等待归属玩家，再尾调 0x44f1f0。
```

### `L685–L707` — fn stop_client(&mut self) -> Vec<StopClientStep>
- Scope: `impl GraphwarBackend`

```rust
/// Linux 0x5147f0..0x514838，先断开、释放客户端，再释放播放器。
/// `stop_client` —— **原版 arm64 `0x406ba4` / 104 字节**（x86 侧**无 Location 锚**，527 外）。
///
/// 逐指令（arm64 `0x406ba4..0x406c0c`）：
///
/// ```text
/// 0x406bb0  ldr  x8,[x0,#0x1e0]      ; 内联客户端槽（niche：0 = None）
/// 0x406bb8  cbz  x8,0x406bcc         ; 客户端为空 ⇒ 跳过 disconnect+drop
/// 0x406bc0  bl   0x4087fc            ; GraphwarGameClient::disconnect(&self.client)
/// 0x406bc8  bl   0x417758            ; drop_in_place<GraphwarGameClient>(&self.client)
/// 0x406bcc  ldr  x8,[x19]            ; 回放播放器槽判别字（self+0x00）
/// 0x406bd0  str  xzr,[x19,#0x1e0]    ; self.client = None
/// 0x406bd4  cmp  x8,#0x2
/// 0x406bd8  b.eq 0x406be4            ; 槽已经是空的（2）⇒ 不要再 drop
/// 0x406be0  bl   0x417b84            ; drop_in_place<GraphwarReplayPlayer>(self+0x00)
/// 0x406be8  str  x8(=2),[x19]        ; 判别字写 2 = 空
/// ```
///
/// ⇒ 语义：**先拆客户端（disconnect + drop），再拆回放播放器；两个槽最后都变空**。
/// 注意判别字**先读**（`0x406bcc`）**后写**（`0x406bd0`）—— 读的顺序对"drop 前先判"没有影响，
/// 但说明这两件事在源码里是相邻的两段，不是 `Option::take()` 那种一条表达式（`take` 只会读一次）。
///
/// ⚠️ 档位：**观测**（逐指令）。x86 侧无锚 ⇒ 不能逐位对拍。
```

### `L710` — `impl GraphwarBackend > fn stop_client(&mut self) -> Vec<StopClientStep>`

```rust
// 0x406bb8：客户端为空就跳过整段
```

### `L713` — inline: `steps.push(StopClientStep::DisconnectClient);`

```rust
// 0x406bc0
```

### `L714` — inline: `steps.push(StopClientStep::DropClient);`

```rust
// 0x406bc8
```

### `L715` — inline: `self.client = None;`

```rust
// 0x406bd0
```

### `L717` — `impl GraphwarBackend > fn stop_client(&mut self) -> Vec<StopClientStep>`

```rust
// 0x406bd4：播放器槽判别字 == 2（空）就不 drop
```

### `L719` — inline: `steps.push(StopClientStep::DropPlayer);`

```rust
// 0x406be0
```

### `L725` — fn local_server_port(&self) -> Option<u16>
- Scope: `impl GraphwarBackend`

```rust
/// 场景读取已完成的交接，避免渲染帧阻塞等待端口。
```

### `L730` — fn stop_server(&mut self)
- Scope: `impl GraphwarBackend`

```rust
/// 0x514860 / 0x406c0c。stop 取走线程，随后由外层 Option 析构其余字段。
```

### `L738–L739` — fn start_server(&mut self, port: Option<u16>, config: ServerThreadConfig)
- Scope: `impl GraphwarBackend`

```rust
/// 0x5148a0 / 0x406c64。第三个 new 实参恒为 false。先启动新线程，再
/// 替换旧槽（0x521700 释放旧句柄，不调用 stop）。config 仅为宿主输入。
```

### `L746–L795` — fn get_next_clip_checkpoint(&self, current: u32) -> Option<u32>
- Scope: `impl GraphwarBackend`

```rust
/// 〔观测〕Linux 0x515140、Android 0x40745c、Windows 0x18018e8a0。
///
/// 逐指令（arm64 `0x40745c..0x4074f8`；T106 逐条读，`llvm-objdump -d --start-address=0x40745c`）：
///
/// ```text
/// 0x40745c  ldr  x8,[x0]              ; x0 = self（播放器槽判别字在 +0x00）
/// 0x407460  cmp  x8,#0x2
/// 0x407464  b.eq 0x4074d4             ; 槽空（2）⇒ 直接 None（0x4074d4 mov w0,wzr / ret）
/// 0x407468  ldp  x8,x9,[x0,#0x48]     ; x8 = clip 检查点表指针(+0x48)、x9 = 表长(+0x50)
/// 0x40746c  cbz  x9,0x407480
/// 0x407480  add x10,x9,x9 / cmp x10,x9 / b.hs 0x4074d4   ; len==0 的残路 ⇒ None
/// 0x407470  cmp  x9,#0x1 / b.ne 0x407490                  ; len>1 走二分
/// 0x407478  mov  x10,xzr / b 0x4074b8                     ; len==1：lo=0 直接判
///   ── 二分（0x407498..0x4074b4）──
/// 0x407498  lsr  x12,x11,#1           ; half = hi/2
/// 0x40749c  add  x13,x12,x10          ; mid  = lo + half
/// 0x4074a0  sub  x11,x11,x12          ; hi  -= half
/// 0x4074a4  ldr  w14,[x8,x13,lsl #2]  ; 表[mid]
/// 0x4074a8  cmp  w14,w1               ; 与实参比
/// 0x4074ac  csel x10,x10,x13,hi       ; **表[mid] > 实参 ⇒ lo 不动**，否则 lo = mid
/// 0x4074b0  cmp  x11,#0x1 / b.hi 0x407498
///   ── 收敛后的等值/邻位判定 ──
/// 0x4074b8  ldr  w11,[x8,x10,lsl #2]  ; 表[lo]
/// 0x4074bc  cmp  w11,w1
/// 0x4074c0  b.ne 0x4074dc             ; 不等 ⇒ 走邻位分支
/// 0x4074c4  mov  w11,#0x1 / add x10,x11,x10   ; 相等 ⇒ idx = lo+1（**严格大于**才返回）
/// 0x4074cc  cmp  x10,x9 / b.lo 0x4074ec       ; idx < len ⇒ 返回表[idx]
/// 0x4074dc  cinc x10,x10,lo           ; 表[lo] < 实参 ⇒ lo+1，否则 lo（取"第一个大于"的下标）
/// 0x4074e4  cmp  x10,x9 / b.hs 0x4074d4       ; 越界 ⇒ None
/// 0x4074ec  ldr  w1,[x8,x10,lsl #2]   ; 返回值 = 表[idx]（w1）
/// 0x4074f0  mov  w0,#0x1 / ret        ; 判定字 w0 = 1 = Some
/// 0x4074d4  mov  w0,wzr / ret         ; 判定字 w0 = 0 = None
/// ```
///
/// ⇒ 语义：**在 clip 检查点表里找第一个严格大于 `current` 的元素**（= `upper_bound`），
/// 没有就返回 `None`。返回形态是 `Option<u32>`：判定字在 `w0`、值在 `w1`（`0x4074f0` 那对
/// `mov w0,#1` + 前一条 `ldr w1`）；空判定是 `w0 = 0`。
///
/// 三个不显然的点：
/// 1. **槽空就直接 None**（`0x407464`），不碰表 —— 与 `stop_client`/`process` 用的是**同一个**
///    `+0x00 == 2` 判据（[`PLAYER_SLOT_EMPTY`]）；
/// 2. **等值也跳过**（`0x4074c4` 相等 ⇒ `idx = lo+1`）⇒ 同一个 tick 连问两次拿到的是**下一个**检查点，
///    这正是"播放下一个 clip"要的语义；
/// 3. 表是**升序**假设（二分），原版没有做有序性校验。
///
/// ⚠️ 档位：**观测**（逐指令；函数名来自 arm64 `.symtab` 的
/// `graphwarrust::graphwar_backend::GraphwarBackend::get_next_clip_checkpoint::h9639fc97afa47d4`）。
/// 读取播放器自己的 `+0x40` 向量，`0x407468` 只取其中的指针和长度。
/// Linux `0x515140` 经槽 `0x9baa68` 由 `save_clip` 调用。macOS 2.0.60 同名入口为
/// `0x30e70` / `0x149398`，2.0.53、2.0.54 的同名查询在播放器，缺少后端空槽判断。
```

### `L800–L802` — fn pause_replay(&mut self)
- Scope: `impl GraphwarBackend`

```rust
// Windows 的内联客户端起点是 +0x1e8，Linux 为 +0x1e0。控制命令先取客户端，
// 再看 +0 的播放器判别字。仅查询剪辑点不走这两个条件。
/// Windows RVA `0x12e510` → `0x18efe0`。
```

### `L810` — fn toggle_replay_pause(&mut self)
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12eba0` → `0x18dd70`。
```

### `L818` — fn is_paused(&self) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x130580` → `0x18f3a0`，任一槽为空时返回 false。
```

### `L824–L826` — fn advance_replay_tick<'a, T: ReplayInjectTarget>(
- Scope: `impl GraphwarBackend`

```rust
// 四个会注入事件的入口与 start_client_to_replay 使用相同的宿主借用。
// 两个槽都有值时才挂接实机画面所需的事件观察，不改变客户端或播放器的所有权。
/// Windows RVA `0x12ea60` 将 `0x18e580` 内联后尾调 `0x18de90`。
```

### `L837` — fn go_to_first_replay_checkpoint<'a, T: ReplayInjectTarget>(
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12fbc0` → `0x18e730`。
```

### `L848` — fn go_to_next_replay_checkpoint<'a, T: ReplayInjectTarget>(
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12f720` → `0x18e5a0`。
```

### `L859` — fn go_to_previous_replay_checkpoint<'a, T: ReplayInjectTarget>(
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12fd70` → `0x18e920`。
```

### `L870` — fn start_lan_broadcaster(&mut self, port: u16) -> std::io::Result<std::net::SocketAddr>
- Scope: `impl GraphwarBackend`

```rust
/// Linux 0x514ea0 / Android 0x407220。只有整个 +0x110 槽为空才 new。
```

### `L888` — `impl GraphwarBackend > fn install_lan(`

```rust
// 0x514eeb 即使 bind 失败也搬入整块。只有 stop 才会解除启动门控。
```

### `L893` — fn stop_lan_broadcaster(&mut self)
- Scope: `impl GraphwarBackend`

```rust
/// Linux 0x514d20 / Android 0x407068。先释放套接字，再析构房间信息和表。
```

### `L956–L957` — fn start_server_broker_handler(
- Scope: `impl GraphwarBackend`

```rust
/// Linux 0x515500 / Android 0x4077bc。先检查 +0x228 的首字，再在栈上 new、
/// start，最后一次性移入 56 字节。地址完整透传，建连期间同样禁止重复启动。
```

### `L977–L978` — fn stop_server_broker_handler(&mut self) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Linux 0x5151b0 / Android 0x4074f8。先在槽内停连接，再释放 Arc 和房间表。
/// 建连线程若未结束，原版也由最后一份引用负责释放（0x5151e7 / 0x40753c）。
```

### `L989` — fn start_server_broker_handler_live(&mut self, addr: Option<std::net::SocketAddr>) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// 无显式地址的离线入口不触发发现。桌面大厅按启动参数选择目录或直接地址。
```

### `L1031–L1033` — fn lan_rooms(
- Scope: `impl GraphwarBackend`

```rust
/// 供 `LanVBoxCore` 等离线检查读取 LAN 快照。实机列表直接迭代 `get_all_games`。
///
/// 返回 `None` 表示未安装活体 LAN 广播器（与原版空槽语义一致：`LanVBoxCore` 提前返回不动行表）。
```

### `L1040–L1042` — fn broker_rooms(
- Scope: `impl GraphwarBackend`

```rust
/// 供 `LanVBoxCore` 等离线检查读取 Broker 快照。实机列表直接迭代 `get_all_games`。
///
/// 返回 `None` 表示未安装活体 Broker 处理器。
```

### `L1049` — fn get_lan_game_info(
- Scope: `impl GraphwarBackend`

```rust
/// 对应 `GraphwarLanBroadcasterV6::get_game_info(addr)` 的快照查询（供 `LanVBoxHost::get_lan_game_info`）。
```

### `L1057` — fn get_broker_game_info(
- Scope: `impl GraphwarBackend`

```rust
/// 对应 `GraphwarServerBrokerHandler::get_game_info(addr)` 的快照查询（供 `LanVBoxHost::get_broker_game_info`）。
```

### `L1065` — fn process_live_network(&mut self) -> BackendNetworkTickSummary
- Scope: `impl GraphwarBackend`

```rust
/// 单独驱动后端已装入的活体 LAN 与 Global Broker 处理器一帧（使用当前单调时钟）。
```

### `L1073` — fn process_live_network_at(
- Scope: `impl GraphwarBackend`

```rust
/// 使用显式单调时间戳驱动后端已装入的活体 LAN 与 Global Broker 处理器一帧。
```

### `L1083–L1087` — fn resubscribe_to_events(&mut self) -> usize
- Scope: `impl GraphwarBackend`

```rust
/// `resubscribe_to_events`（x86 **`0x514d80`** / FDE `0x112`；arm64 `0x407114`）。
///
/// 把 `+0x1d8` 那张登记表**逐条**再走一次 [`Self::subscribe_to_event_with_id`]，
/// 返回重订阅条数。客户端槽为空（`+0x1e0 == None`）时**每次调用都走"客户端为 None"的早退分支**
/// （`0x514e2e mov rsi,[rbx+0x1e0]` + `0x514e38 cmovne`：为 0 就传 null）。
```

### `L1090` — `impl GraphwarBackend > fn resubscribe_to_events(&mut self) -> usize`

```rust
// 0x514d8b 只借用一次表。0x514e13 在每个桶恰好克隆一次供闭包持有。
```

### `L1104–L1126` — fn subscribe_to_event_with_id(
- Scope: `impl GraphwarBackend`

```rust
/// `subscribe_to_event_with_id`（x86 **`0x515320`** / FDE `0xc9`；arm64 `0x407580`）。
///
/// 逐指令（x86）：
/// ```text
/// 0x515334 test rsi,rsi / je 0x515399     ; 客户端为 None ⇒ 释放 Rc 后返回（什么都不注册）
/// 0x515355 mov edi,0x10 / mov esi,8       ; 分配 16 字节闭包捕获体
/// 0x51536a mov [rax],rbx                  ;   捕获[0] = subscriptions（登记表 Rc 指针）
/// 0x51536d mov [rax+8],ebp                ;   捕获[8] = 事件 id（u32）
/// 0x515370 add r12,8                      ; GraphwarEventHandler 在内联客户端 +0x08
/// 0x515374 lea r8,[0x961fa8]              ; dyn FnMut vtable（见下）
/// 0x515393 jmp [0x9bac88] -> 0x3d38f0      ; tail-call GraphwarEventHandler::subscribe_to_event
/// ```
///
/// **闭包本体（本轮新证据，解掉 T82 的 2 条 `unknown`）**：`0x961fa8` 这张 vtable 是
/// `dyn FnMut(&GraphwarEvent)` 的布局 —— `+0x00` drop_in_place = `0x520ce0`、
/// `+0x08` size = `0x10`（= 上面的 16 字节捕获体）、`+0x10` align = `8`、
/// `+0x18` 为消费环境的 `0x520100`，`+0x20` 为复用环境的 `0x5153f0`。
/// 在事件泵中反复执行的是后者。两者对应同一个闭包。
/// 闭包体（arm64 `0x407688` 有真名）：`subscriptions.borrow_mut().get_mut(&id)` 命中就
/// `handler(event)`（arm64 `0x407760 ldp x0,x8,[x15,#-0x10]` + `0x407764 ldr x8,[x8,#0x20]`
/// + `0x40776c blr x8`：**经 vtable +0x20 = call_mut 再派发一层**）。
///
/// 〔观测〕捕获体中只有 Rc 和 id。即使 id 被覆盖，旧转发器仍按此刻的值派发。
```

### `L1136` — `impl GraphwarBackend > fn subscribe_to_event_with_id(`

```rust
// 0x3d469a..0x3d46ad 对未知名字触发 explicit panic。
```

### `L1145–L1153` — fn start_client_to_replay<'a, T: ReplayInjectTarget>(
- Scope: `impl GraphwarBackend`

```rust
/// `start_client_to_replay`（x86 **`0x514f20`** / FDE `0x213`；arm64 `0x4072b0`）。
///
/// 逐指令的 7 步见 [`ReplayStartStep`]；两条**不显然**的判据：
/// * `0x514fe8 cmp dword [rbx],2; je skip` —— 旧槽 `tag == 2` 才**不**析构旧播放器；
/// * `0x515041` 同一条比较是**第二次**读，`== 2` 走 panic 分支（`0x515066` 用
///   `src/graphwar_backend.rs` 的 Location 报错，`0x1b02f9`）⇒ 装完播放器后判别字**不允许**是 2。
///
/// 安装并重订阅之后才附加宿主，首段注入使用的也是内联客户端。
/// 0x514f20 的原版执行见 tools/replay_player_oracle.py。
```

### `L1161` — `impl GraphwarBackend > fn start_client_to_replay<'a, T: ReplayInjectTarget>(`

```rust
// 0x514f4f, 0x514f6f
```

### `L1166` — `impl GraphwarBackend > fn start_client_to_replay<'a, T: ReplayInjectTarget>(`

```rust
// 0x514f9a。0x514fa6..0x514fe4 先替换旧客户端，再检查旧播放器。
```

### `L1177` — `impl GraphwarBackend > fn start_client_to_replay<'a, T: ReplayInjectTarget>(`

```rust
// ⑥ 0x51503c call 0x514d80
```

### `L1181` — `impl GraphwarBackend > fn start_client_to_replay<'a, T: ReplayInjectTarget>(`

```rust
// 0x515052。首项为 0 时直接跳到下一项。
```

### `L1191–L1201` — fn process(&mut self, host: &mut dyn BackendProcessHost) -> Vec<ProcessStep>
- Scope: `impl GraphwarBackend`

```rust
/// 原版 `GraphwarBackend::process`（60 Hz 每帧主循环驱动，三平台反汇编核验）。
///
/// 逐指令执行顺序（证据档：**逐位/观测**）：
/// 1. 门控检查客户端槽（偏移 480，`self.client.is_some()`）：
///    - 若回放播放器槽非空（`replay.is_some()`），先调用 `host.process_replay_player(player)`；
///    - 随后把同一客户端传给 `host.process_game_client`；
/// 2. 若 `lan_broadcaster.is_some()`：
///    - 当 `server.is_some() && client.is_some()` 且 GSM 当前处于 `Setup` 状态且服务端端口已就绪时，
///      直接读客户端四个管理器，构造当帧房间信息。
///    - 随后处理 LAN 的接收、发送与过期。
/// 3. 最后处理已安装的 broker。
```

### `L1206` — fn process_at(
- Scope: `impl GraphwarBackend`

```rust
/// 使用显式单调时间戳执行原版 `GraphwarBackend::process` 主循环（同步驱动活体 LAN 与 Broker 处理器）。
```

### `L1245–L1247` — fn refresh_lan_room(&mut self) -> Option<u16>
- Scope: `impl GraphwarBackend`

```rust
/// 内联于原版 process（Linux 0x515e22..0x5160d5、Android 0x407f4c..0x4081a4）。
/// 只在客户端完成本帧处理后读表。缺服务端、非 Setup 或未取到端口时
/// 跳过刷新，LAN 自身的定时收发照常进行。空房名也原样传给 set_room_info。
```

### `L1284–L1288` — fn connect_local_server(&mut self) -> Vec<LocalClientStartStep>
- Scope: `impl GraphwarBackend`

```rust
/// 宿主侧有状态入口：对应原版 `start_client_to_local_server`（观测）。
///
/// 双前置守卫：必须先启动本机服务端（`self.server.is_some()`）且拿到有效端口 `Some(port)`。
/// 成功时装入客户端，重订阅后请求默认房名。两个网络入口都不改播放器槽。
/// 根节点正常切换会话时先调用 stop_client，见 tools/backend_subscription_oracle.py。
```

### `L1293` — fn offline_client(
- Scope: `impl GraphwarBackend`

```rust
/// 离线装配探针跳过套接字 I/O，使用与实际客户端相同的模块和订阅。
```

### `L1303–L1304` — fn start_client_to_local_server(
- Scope: `impl GraphwarBackend`

```rust
/// 〔观测〕0x515590。0x51560b 构造，0x51564c/58 建立并安装录制器，
/// 0x515666 连接。0x5156be 替换旧客户端，0x5156eb 重订，0x5157d3 构造 22。
```

### `L1347–L1350` — fn connect_remote_server(
- Scope: `impl GraphwarBackend`

```rust
/// 宿主侧有状态入口：对应原版 `start_client_to_remote_server(&SocketAddr)`（观测）。
///
/// 使用调用方已解析好的 `SocketAddr`（不执行 DNS 解析）创建客户端、连接、替换旧客户端槽、
/// 然后重订阅全部已登记事件。
```

### `L1358–L1359` — fn start_client_to_remote_server(
- Scope: `impl GraphwarBackend`

```rust
/// 〔观测〕0x5159a0。0x515a03/0f 建立并安装录制器，0x515a1d 连接，
/// 0x515a73 替换客户端，0x515aa5 重订。远端路径不发命名请求。
```

### `L1390–L1392` — fn request_add_bot(&mut self, level: u32) -> bool
- Scope: `impl GraphwarBackend`

```rust
// Windows COFF 保留后端和客户端两层方法。Linux 把八个入队分支内联到
// 房间按钮闭包。复原端 bool 供宿主观察是否已转交请求，不代表服务器应答。
/// Windows RVA `0x12e860` → `0x1314d0`。还需连接编号才能发送。
```

### `L1397` — fn request_team_change(&mut self, player_id: u32) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12eb30`。客户端 `0x131fe0`。
```

### `L1404` — fn request_remove_player(&mut self, player_id: u32) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12ed00`。客户端 `0x1322b0`。
```

### `L1411` — fn request_add_soldier(&mut self, player_id: u32) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12eaa0`。客户端 `0x131f80`。
```

### `L1418` — fn request_remove_soldier(&mut self, player_id: u32) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12eef0`。客户端 `0x132310`。
```

### `L1425` — fn request_axis_mode_change(&mut self) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12f210`。客户端 `0x132370`。
```

### `L1432` — fn request_function_mode_change(&mut self) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12f740`。客户端 `0x132570`。
```

### `L1439` — fn request_turn_mode_change(&mut self) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12f2f0`。客户端 `0x132510`。
```

### `L1446` — fn request_time_mode_change(&mut self) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12f280`。客户端 `0x1324b0`。
```

### `L1453` — fn request_lock_change(&mut self) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12eb10`。客户端 `0x132040`。
```

### `L1460` — fn set_game_name(&mut self, name: String) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12e6b0`，Linux `0x4c2990`。接管字符串，即使还没有客户端。
```

### `L1468` — fn function_text_update(&mut self, text: &str) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// Windows RVA `0x12ebc0`，Linux `0x3a54e0`。保留独立副本，把传入的原文借给客户端。
```

### `L1476–L1477` — fn button_pressed(&mut self, command: &str) -> BackendButtonAction
- Scope: `impl GraphwarBackend`

```rust
/// Linux 0x514a10。回车、键盘按钮和普通按钮命令均在本次调用内处理。
/// 返回值记录转发到哪个分支，不表示服务器已接受。
```

### `L1486` — `impl GraphwarBackend > fn button_pressed(&mut self, command: &str) -> BackendButtonAction`

```rust
// Linux 0x514aa6 与 Windows 0x12e7c7 均在检查客户端前复制。
```

### `L1496` — fn has_client(&self) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// 客户端槽（偏移 480）是否已装配。
```

### `L1501` — fn is_replay_active(&self) -> bool
- Scope: `impl GraphwarBackend`

```rust
/// 当前是否处于活体回放模式（客户端槽非空且回放槽判别字不等于 `PLAYER_SLOT_EMPTY`）。
```

### `L1507` — trait BackendProcessHost

```rust
/// [`GraphwarBackend::process`] 的运行时宿主回调接口（解耦 60 Hz 编排逻辑与具体子系统实现）。
```

### `L1515` — fn set_lan_room_info(&mut self, _port: u16)
- Scope: `trait BackendProcessHost`

```rust
// 仅观察已完成的操作，不能代替后端提供端口或广播内容。
```

### `L1521` — struct LiveNetworkBackendHost

```rust
/// 离线装配跳过客户端事件处理，LAN 和 Broker 仍然走原路径。
```

### `L1535` — struct RecordingBackendHost

```rust
/// 记录每次调用轨迹的轻量 [`BackendProcessHost`] 实现，便于控制器接线与真值测试。
```

### `L1569` — enum LocalClientStartStep

```rust
/// [`GraphwarBackend::start_client_to_local_server`] 的装配步骤。
```

### `L1581` — enum RemoteClientStartStep

```rust
/// [`GraphwarBackend::start_client_to_remote_server`] 的装配步骤。
```

### `L1592` — enum BackendButtonAction

```rust
/// [`GraphwarBackend::button_pressed`] 的动作分派结果。
```

### `L1609–L1610` — fn empty_slot_tags_match_the_instruction_immediates()
- Scope: `mod lifecycle_tests`

```rust
/// `0x406be8 mov w8,#0x2` / `0x406c48 mov w8,#0x4`：两个槽的"空"判别字。
/// 契约断言（不含语义）：钉住常量与指令立即数的对应关系。
```

### `L1617` — fn stop_client_disconnects_then_clears_both_slots()
- Scope: `mod lifecycle_tests`

```rust
/// `stop_client`：客户端那段是**有才拆**；播放器那段按判别字 2 决定 drop。
```

### `L1620` — `mod lifecycle_tests > fn stop_client_disconnects_then_clears_both_slots()`

```rust
// ① 两个槽都满：disconnect → drop client → drop player → 判别字=2
```

### `L1636` — `mod lifecycle_tests > fn stop_client_disconnects_then_clears_both_slots()`

```rust
// ② 客户端为空：跳过前两步；播放器槽已经是 2 ⇒ 连 drop 也不做
```

### `L1652` — `mod lifecycle_tests > fn inline_backend_slots_match_native_image()`

```rust
// PE 0x12fed7, 0x12ff12..0x12ff3d. The trailing address is host state.
```

### `L1787–L1789` — fn get_next_clip_checkpoint_is_a_strict_upper_bound()
- Scope: `mod denom_t106_tests`

```rust
/// `get_next_clip_checkpoint` = **upper_bound**（严格大于）。用例覆盖
/// 0x4074c4（等值 +1）、0x4074dc（小于 +1）、0x4074e0（大于不动）、0x4074cc/0x4074e4（越界 None）、
/// 0x407464（槽空 None）、0x40746c（空表 None）六条分支。
```

### `L1793` — inline: `b.replay = Some(Default::default());`

```rust
// != 2 ⇒ 槽里有活的播放器（0x407460 判据）
```

### `L1799` — `mod denom_t106_tests > fn get_next_clip_checkpoint_is_a_strict_upper_bound()`

```rust
// ① 等值 ⇒ 返回**下一个**（0x4074c4 相等就 lo+1）
```

### `L1801` — `mod denom_t106_tests > fn get_next_clip_checkpoint_is_a_strict_upper_bound()`

```rust
// ② 落在两值之间 ⇒ 返回上一个的上界（0x4074dc 小于 ⇒ lo+1）
```

### `L1803` — `mod denom_t106_tests > fn get_next_clip_checkpoint_is_a_strict_upper_bound()`

```rust
// ③ 小于首元素 ⇒ 返回首元素（0x4074e0 lo 不动）
```

### `L1805` — `mod denom_t106_tests > fn get_next_clip_checkpoint_is_a_strict_upper_bound()`

```rust
// ④ 等于末元素 ⇒ 越界（0x4074cc cmp x10,x9 / b.hs）
```

### `L1807` — `mod denom_t106_tests > fn get_next_clip_checkpoint_is_a_strict_upper_bound()`

```rust
// ⑤ 大于一切 ⇒ None
```

### `L1811–L1812` — fn get_next_clip_checkpoint_skips_duplicates()
- Scope: `mod denom_t106_tests`

```rust
/// 重复值：`[100,100,200]` 对 `100` 必须返回 `200`（等值跳过**所有**相同值）。
/// 原版靠"相等 ⇒ lo+1"这一条实现，没有去重逻辑（0x4074c4 之后没有回退循环）。
```

### `L1819` — `mod denom_t106_tests > fn get_next_clip_checkpoint_skips_duplicates()`

```rust
// 单个元素 + 等值 ⇒ 空（0x407478 len==1 的 `mov x10,xzr` 路径）
```

### `L1825` — fn get_next_clip_checkpoint_early_returns()
- Scope: `mod denom_t106_tests`

```rust
/// 两个早退判据：槽空（0x407464）与空表（0x40746c → 0x407480）。
```

### `L1828` — `mod denom_t106_tests > fn get_next_clip_checkpoint_early_returns()`

```rust
// ① 播放器槽空（判别字 2）
```

### `L1832` — `mod denom_t106_tests > fn get_next_clip_checkpoint_early_returns()`

```rust
// ② 槽活着但表空
```

### `L1838–L1839` — fn lan_slot_empty_sentinel_matches_instructions()
- Scope: `mod denom_t106_tests`

```rust
/// `0x407e10 mov x9,#-0x7fffffffffffffff` + `0x407e1c str x9,[x21,#0x110]`：LAN 槽的"空"编码。
/// 契约断言（不含语义）：钉住常量与指令立即数的对应关系。
```

### `L1847` — `mod denom_t106_tests > fn lan_slot_empty_sentinel_matches_instructions()`

```rust
// 新后端里 LAN 槽必须是空的（new 写的就是那个哨兵）
```

### `L1886–L1887` — fn broker_slot_layout_matches_instructions()
- Scope: `mod denom_t106_tests`

```rust
/// broker 槽的布局契约：handler 对象 0x38 字节、`HashMap` 在对象内 +0x8（绝对 +0x230）、
/// 空编码 = 首字 0（**不是** LAN 那个 0x8000…0001 哨兵）。指令：0x407800–0x40781c / 0x4077d0 / 0x407510。
```

### `L1918–L1920` — fn get_next_clip_checkpoint_matches_partition_point()
- Scope: `mod denom_t106_tests`

```rust
/// 差分对拍：我方这段循环与 `partition_point(|&c| c <= current)`（upper_bound 的另一种写法）
/// 在 200 组随机升序表上必须逐值相同 —— 这是**规格级**对拍（两边都是同一句话的实现），
/// 用来抓"二分收敛位置差一"这类手抄错误，不当作复原证据。
```

### `L1933` — inline: `table.sort_unstable();`

```rust
// 原版假设升序
```
