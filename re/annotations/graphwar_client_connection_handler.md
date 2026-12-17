# Reverse-Engineering Annotations: `src/graphwar_client_connection_handler.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_client_connection_handler.rs`)
- **Current location**: `src/graphwar_client_connection_handler.rs`
- **Migrated comment lines**: 492 full-line comments (246 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L40`

```rust
//! 原版 `graphwar_client_connection_handler.rs` 的复原（客户端联机那一半）。
//!
//! 证据口径（全部可指到字节，逐条写在下面的常量旁边）：
//!
//! * **arm64 2.0.60 未 strip 构建**——`lib/arm64-v8a/libgraphwarrust.so`
//!   （Android 版，`.symtab` 有 18793 个 `FUNC`）。本文件的 arm64 地址 = 该 `.so` 的
//!   ELF 虚地址（`readelf -sW` 口径），直接可用 `objdump`/capstone 复核。
//! * **x86 steam 2026-08-28 构建**——地址 = ELF 虚地址（`objdump` 口径，Ghidra = `+0x100000`）。
//!   交叉证据包括 panic::Location、本体调用目标和构造时登记的回调虚表。
//!   线帧、模块状态与事件顺序由 `tools/client_connection_oracle.py` 直接从原版取样。
//!
//! # 这个模块是什么
//!
//! 客户端一侧的**连接状态机 + 帧转发器**。它不解析任何报文内容：业务事件由
//! `GraphwarEventHandler` 派发进来，本模块只负责"发出去"和"把收到的字节流交给
//! `GraphwarRemoteEventHandler`"。
//!
//! 部件关系（全部来自 arm64 反汇编）：
//!
//! ```text
//! GraphwarGameClient::new(addr)          @0x409c70  -> 本模块 new()          @0x48b048
//! GraphwarGameClient::connect()          @0x40aae0  -> 本模块 connect()      @0x48b8a4
//! GraphwarGameClient::disconnect()       @0x4087fc  -> 本模块 disconnect()   @0x48a8a0
//! GraphwarEventHandler::subscribe_to_event("tick_event")                   -> tick()      @0x48b468
//! GraphwarEventHandler::subscribe_to_event("connected_to_server_event")    -> handle_connected_to_server() @0x48af7c
//! GraphwarEventHandler::subscribe_to_event(<24 个 *_request_event>)        -> forward_event() @0x48ac54
//! ```
//!
//! 本模块**不做 DNS、不做地址解析**：它拿到的是一个已经解析好的 `SocketAddr`
//! （见 [`SocketAddrSlot`]）。地址从哪来是 `graphwar_backend.rs` 的事。
//!
//! # 一句话答案（四个问题的 (a)(c)）
//!
//! * **状态机只有 4 个状态**（0..3），且**不是** `docs/14` 的 `GameState`（8 个）——
//!   两套完全独立：`ConnectionState` 在 `Mutex<ConnectionState>` 里（1 字节），
//!   `GameState` 在 `GraphwarGameStateManager` 里。唯一的交点是"连接失败时把
//!   `GameState` 置 7"。
//! * **没有心跳**：本模块从不发 `GameHeartbeat`；断线靠读写错误发现，不靠超时。
//!
//! ⚠️ 按 `AGENTS.md` §0.2：本文件的 `cargo test` 是**回归保护，不是复原证据**。
```

## Item & Inline Reverse-Engineering Comments

### `L42–L44`

```rust
// ---------------------------------------------------------------------------
// 0. 模块身份：函数表与锚定等级
// ---------------------------------------------------------------------------
```

### `L46` — const MODULE: &str = "graphwar_client_connection_handler"

```rust
/// 原版模块名（`.symtab` 里的 `graphwarrust::graphwar_client_connection_handler`）。
```

### `L49` — const SOURCE_FILE: &str = "src/graphwar_client_connection_handler.rs"

```rust
/// 源文件名。`.data.rel.ro` 里 16 条 `panic::Location` 全部指向它（arm64 `0x18e4ef`）。
```

### `L52–L53` — enum Link

```rust
/// 与真二进制对照的锚定强度。分级沿用 `fixtures/name_to_addr.tsv` 的判据：
/// 同一个 `(file, line, col)` 在两条架构上都**只被这一个函数引用**才叫 `Unique`。
```

### `L56` — `enum Link`

```rust
/// 双向唯一 `(file,line,col)` 锚。
```

### `L58–L59` — `enum Link`

```rust
/// 无直接一对一锚，但按「一个名字只对应一个地址」消去后只剩一个候选
/// （`handle_connected_to_server` 就是这样落地的）。
```

### `L61` — `enum Link`

```rust
/// 构造时的闭包虚表、WeakCaller 调用目标和 ARM64 adr 三者吻合。
```

### `L63` — `enum Link`

```rust
/// 编译器线程入口。与四个源码位置及传入的闭包环境一起确定。
```

### `L65` — `enum Link`

```rust
/// 原版执行的调用点、实参及写回与具名版本吻合。无一对一 Location 锚。
```

### `L67` — `enum Link`

```rust
/// 共用该表类型的其他模块仍有未定位的入口。
```

### `L71` — struct Func

```rust
/// 一个已归属的函数。
```

### `L75` — `struct Func`

```rust
/// arm64 2.0.60 构建的 ELF 虚地址。
```

### `L77` — `struct Func`

```rust
/// arm64 `.symtab` 记录的字节长度。
```

### `L79` — `struct Func`

```rust
/// x86 steam 2026-08-28 地址（`None` = 该构建里没有可锚定的入口）。
```

### `L84–L90` — const FUNCTIONS: &[Func] = &[

```rust
/// 本模块的 8 个方法 + 3 个订阅闭包，共 **11 个 `FUNC`**（`drop_in_place` 胶水不算）。
///
/// 真值：`readelf -sW libgraphwarrust.so | grep graphwar_client_connection_handler`。
/// 三个闭包是 `GraphwarEventHandler::subscribe_to_event` 的处理器，它们分别把
/// `weak_caller` 打到 `forward_event` / `handle_connected_to_server` / `tick` 上
/// （arm64 `0x48afe0 adr x1,#0x48ac54`、`0x48b010 adr x1,#0x48af7c`、
/// `0x48b03c adr x1,#0x48b468`）。
```

### `L96`

```rust
// 0x4599c2 / 0x4599e2 / 0x45999f 的 lea 目标与上面三个 adr 顺序一致。
```

### `L106–L129` — const LOCATIONS: &[(u32, u32)] = &[

```rust
/// 本模块在 `.data.rel.ro` 里的**全部 16 条** `panic::Location`，按行号排序。
///
/// 这不是"可能的 panic 点"，而是**真的**引用到的：arm64 扫描 5301 个 Location，
/// 属于本文件的 16 条全部被本模块的代码引用，没有一条落在别的模块里。
/// 用它可以把源码骨架画出来（行号 = 源码行）：
///
/// ```text
///  65 new: Rc::new_cyclic 里 RefCell 重入 panic
/// 124 connect: 连接状态 lock().unwrap()
/// 135 connect 线程: set_nonblocking().unwrap()  <- "Cannot set client tpc stream non-blocking"
/// 136 connect 线程: 第一个 lock().unwrap()
/// 137 connect 线程: 第二个 lock().unwrap()
/// 140 connect 线程: 失败状态 lock().unwrap()
/// 150 disconnect: 写事件那段的 unwrap
/// 156 disconnect: 关流那段的 unwrap
/// 157 disconnect: ConnectionState lock().unwrap()
/// 161 get_connection_state: lock().unwrap()
/// 190 tick: 事件队列 borrow_mut
/// 198 tick: get_module_wk().unwrap()
/// 199 tick: 状态管理器 borrow_mut
/// 206 tick: join().unwrap()  <- "Failed to join connection thread."
/// 249 handle_connected_to_server: panic!("explicit panic")  <- 收到的不是 ConnectedToServer
/// 255 forward_event: 流缓冲 lock().unwrap()
/// ```
```

### `L149–L151`

```rust
// ---------------------------------------------------------------------------
// 1. ConnectionState —— 4 个状态，1 字节
// ---------------------------------------------------------------------------
```

### `L153–L169` — enum ConnectionState

```rust
/// 连接状态。**4 个变体，占 1 字节**，放在 `Arc<Mutex<ConnectionState>>` 里。
///
/// 布局证据（arm64）：`Mutex` 的 `data` 字节在 `+0x15`，`poison` 在 `+0x14`，
/// `futex` 在 `+0x10`；`get_connection_state` 就是 `ldrb w0,[x20,#0x15]`
/// （arm64 `0x48ae70`），返回 1 字节 ⇒ 枚举只有 1 字节。
///
/// 取值证据（谁写）：
///
/// | 值 | 写入点 | arm64 |
/// |---|---|---|
/// | 0 | `disconnect`（关流之后无条件写） | `0x48aa10 strb wzr,[x20,#0x15]` |
/// | 1 | `connect`（起线程**之前**写） | `0x48b900 strb #1,[x21,#0x15]` |
/// | 2 | 连接线程：TCP 成功（`set_nonblocking` 之后） | `0x48de10 strb #2` |
/// | 3 | 连接线程：TCP 失败（`connect_timeout` 返回 `Err`） | `0x48dd1c strb #3` |
///
/// 取值证据（谁读）：只有 `tick` 读（`get_connection_state`），判据是
/// `cmp w8,#2; b.lo`（`0x48b4a4`）与 `b.ne`（`0x48b4b0`）⇒ 分成 `<2` / `==2` / `>2` 三段。
```

### `L173` — `enum ConnectionState`

```rust
/// 0：没有连接（初值、以及 `disconnect` 之后）。
```

### `L175` — `enum ConnectionState`

```rust
/// 1：`connect()` 已调用、连接线程还在跑。
```

### `L177` — `enum ConnectionState`

```rust
/// 2：TCP 已建立（尚未握手）。`tick` 看到它就发 `NewConnectionRequest`。
```

### `L179` — `enum ConnectionState`

```rust
/// 3：连接线程失败。`tick` 看到它就把 `GameState` 置 7。
```

### `L184` — const COUNT: u8 = 4
- Scope: `impl ConnectionState`

```rust
/// 4 个变体，判别值就是 `0..=3`（没有 niche、没有跳号）。
```

### `L187–L189` — fn from_u8(v: u8) -> Option<Self>
- Scope: `impl ConnectionState`

```rust
/// 从 `Mutex` 里读出来的那个字节还原。
///
/// >4 的值在真二进制里不存在（写入点只有 4 个），返回 `None` 而不是猜一个。
```

### `L205–L207`

```rust
// ---------------------------------------------------------------------------
// 2. tick：状态机唯一的消费者（纯判定）
// ---------------------------------------------------------------------------
```

### `L209` — enum TickAction

```rust
/// `tick()` 对状态机做的一件事。
```

### `L212` — `enum TickAction`

```rust
/// 什么都不做（连接线程还在跑、或已经断线）。
```

### `L214` — `enum TickAction`

```rust
/// 把 `NewConnectionRequestEvent{major:"2.0", minor:"60"}` 塞进事件队列（由队列线程写 socket）。
```

### `L216` — `enum TickAction`

```rust
/// `GraphwarGameStateManager::set_state(7)`。
```

### `L220–L236` — fn tick_action(latched: bool, state: ConnectionState) -> TickAction

```rust
/// `tick` 前半段的判定（状态机部分），已把"闩锁"算进去。
///
/// 真二进制（arm64 `0x48b488..0x48b510`）：
///
/// ```text
/// if self.latched { return }                 // 0x48b488 ldrb w8,[x0,#0x68]; tbnz w8,#0 → 0x48b594
/// match state {
///    0 | 1          => {},                   // 0x48b4a4 cmp w8,#2; b.lo
///    2              => send NewConnectionRequest,  // 0x48b4b4
///    _ /* >= 3 */   => game_state_manager.set_state(7),  // 0x48b514 -> 0x48ae398
/// }
/// self.latched = true;                       // 两条分支都写：0x48b4b8 / 0x48b518 strb #1,[x19,#0x68]
/// ```
///
/// **闩锁（`self+0x68`）是本模块的关键设计**：状态机每个 `connect()` 只动作一次。
/// `connect()` 里 `strb wzr,[x19,#0x68]`（`0x48b928`）清零，`tick()` 里置 1。
/// 没有它，状态 2 会在每一帧都重发 `NewConnectionRequest`。
```

### `L248–L251` — const GAME_STATE_ON_CONNECT_FAILED: u8 = 7

```rust
/// 连接失败时被置的 `GameState`。arm64 `0x48b564 mov w1,#7` + `bl …set_state`。
///
/// ⚠️ `7` 是 `GraphwarGameStateManager::set_state` 的**入参**，不是 `docs/14` 表里的
/// 编号；该编号的语义（哪个界面）**未知**，只有"失败 → 7"这一条是观测。
```

### `L254–L256`

```rust
// ---------------------------------------------------------------------------
// 3. connect / 连接线程：迁移与超时
// ---------------------------------------------------------------------------
```

### `L258–L264` — const CONNECT_TIMEOUT_SECS: u64 = 30

```rust
/// 连接线程的超时（秒）。
///
/// 证据：arm64 `0x48dcc8 add x8,sp,#8`（sret）→ `0x48dccc mov w1,#0x1e`
/// → `0x48dcd0 mov w2,wzr` → `0x48dcd4 bl TcpStream::connect_timeout`
/// ⇒ `Duration{secs: 30, nanos: 0}`。
///
/// 这是**唯一的**时间常量：没有重连退避、没有心跳周期。
```

### `L267` — const CONNECT_API: &str = "std::net::TcpStream::connect_timeout"

```rust
/// `connect()` 调用的 socket API（用于说明"为什么需要 30 秒"：它必须等三路握手）。
```

### `L270–L275` — fn state_after_connect_attempt(tcp_established: bool) -> ConnectionState

```rust
/// 连接线程结束后的状态迁移。
///
/// 真二进制：成功分支先 `set_nonblocking(true)`（失败则 `unwrap`，见
/// [`LOCATIONS`] 的 135 行），再把 fd 塞进 [`HandlerField::STREAM`] 那个
/// `Mutex<Option<TcpStream>>`（`None` 用 fd `-1` 表示，`cmn w0,#1` 判它），最后写 2；
/// 失败分支不碰流，直接写 3。
```

### `L284–L288` — const MSG_SET_NONBLOCKING: &str = "Cannot set client tpc stream non-blocking"

```rust
/// `set_nonblocking` 失败时的 `expect` 文案（41 字节）。
///
/// 真值：arm64 `0x1a0777`，`mov w1,#0x29`（= 41）。原文
/// `Cannot set client tpc stream non-blocking`——**`tpc` 是原版的拼写错误**，
/// 照抄不改（同族的 `Cannot set server tcp stream non-blocking` 是对的）。
```

### `L291` — const MSG_SPAWN_FAILED: &str = "failed to spawn thread"

```rust
/// `thread::spawn` 失败时的 `expect` 文案（22 字节，arm64 `0x1a0718`）。
```

### `L294` — const MSG_JOIN_FAILED: &str = "Failed to join connection thread."

```rust
/// `join()` 失败时的 `expect` 文案（33 字节，arm64 `0x1a0756`）。
```

### `L297–L299`

```rust
// ---------------------------------------------------------------------------
// 4. 握手与事件号
// ---------------------------------------------------------------------------
```

### `L301–L306` — const NEW_CONNECTION_REQUEST_MAJOR: &str = "2.0"

```rust
/// `NewConnectionRequestEvent` 的两个版本字段。
///
/// 真值：`GraphwarEvent::make_new_connection_request_event`（arm64 `0x4693c0`）
/// 在堆上直接写 `"2.0"`（`mov w9,#0x2e32` = `"2."`，`mov w8,#0x30` = `'0'`）
/// 和 `"60"`（`mov w9,#0x3036` = `"60"`）。与抓包
/// `{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}` 一致。
```

### `L310–L319` — const EVENT_CONNECTED_TO_SERVER: u64 = 0x8000_0000_0000_0007

```rust
/// `GraphwarEvent` 的**内部**判别值（不是协议 tag！），高位恒为 `0x8000_0000_0000_00xx`。
///
/// 本模块只碰两个：
///
/// * `0x8000_0000_0000_0007` = `handle_connected_to_server` 唯一接受的那个事件
///   （arm64 `0x48af80 mov x9,#-0x7ffffffffffffff9` 再 `cmp`）。它带着
///   `connection_id`（`ldr w8,[x1,#8]`），写进 [`HandlerField::CONNECTION_ID`]。
/// * `0x8000_0000_0000_0006` = 断线时**自己合成**的那个事件（16 字节常量在
///   arm64 `0x198680`，值为 `06 00 … 80 | 00 … 80`），再把 `connection_id` 填到
///   `+0x20`，然后**本地**走一遍 `GraphwarRemoteEventHandler::handle_server_remote_event`。
```

### `L323–L327` — const STREAM_READ_NONE: u64 = 0x8000_0000_0000_004a

```rust
/// `GraphwarStreamBuffer::read_event` 的两个"没有事件"返回值（arm64 `0x48b5fc`/`0x48b600`）。
///
/// * `0x…4a` 为 Ok(None)。原版半包或解码失败都会返回此值。
/// * `0x…4b` 为 Err(io::Error)。Linux `0x45a146` 从结果 +8 取出错误，
///   `0x447470` 提取种类，`0x45a156` 比较 WouldBlock。EOF 也走 Err。
```

### `L331–L334` — const ERROR_KIND_WOULD_BLOCK: u8 = 13

```rust
/// `io::ErrorKind::WouldBlock` 的判别值（arm64 `0x48b67c cmp w8,#0xd`）。
///
/// 非阻塞 socket 读空就是这个错，`tick` 把它当成"这一帧没数据"直接吞掉；
/// **其它**错误才算断线。
```

### `L337–L339` — fn read_error_dispatches_local_event(word0: u32) -> bool

```rust
/// 读线程遇到致命错误时的处理：**只有当已经握手过（`connection_id` 有效）**才合成
/// 断线事件；否则静静丢掉（arm64 `0x48b698 tbz w8,#0 → 0x48b6c4`，bit0 是
/// [`HandlerField::CONNECTED`] 的最低位）。
```

### `L344–L346`

```rust
// ---------------------------------------------------------------------------
// 5. 订阅表：26 个事件名
// ---------------------------------------------------------------------------
```

### `L348` — const EVENT_TICK: &str = "tick_event"

```rust
/// 连接到 `tick` 的事件名。arm64 `0x1a016a`，长度 `0xa`（`mov w2,#0xa`）。
```

### `L351` — const EVENT_CONNECTED_TO_SERVER_NAME: &str = "connected_to_server_event"

```rust
/// 连接到 `handle_connected_to_server` 的事件名。arm64 `0x1a01ce`，长度 `0x19`。
```

### `L354–L362` — const FORWARDED_REQUEST_EVENTS: [&str; 24] = [

```rust
/// 24 个**原样转发**给服务器的事件名（`forward_event`）。
///
/// 真值：`new` 在栈上摆了一张 24 项 `(&str, usize)` 表（arm64 `0x48b15c..0x48b298`，
/// 每项 `0x10` 字节），然后循环 24 次调 `subscribe_to_event`（`cmp x25,#0x19`，
/// `x25` 从 1 起 ⇒ 24 次）。顺序 = 表里的顺序 = 下面的顺序，**不是**字母序。
///
/// 为什么是"转发"：三个闭包里只有这个的 `adr x1,#0x48ac54` 指向 `forward_event`
/// （`0x48b03c adr x1,#0x48b468` 指的是 `tick`，`0x48b010 adr x1,#0x48af7c` 指的是
/// `handle_connected_to_server`）；`forward_event` 只做 `write_event`，不解析。
```

### `L390` — const SUBSCRIBED_EVENT_COUNT: usize = FORWARDED_REQUEST_EVENTS.len() + 2

```rust
/// 本模块一共订阅多少个事件名：24 个转发 + `tick_event` + `connected_to_server_event`。
```

### `L393–L398` — const HEARTBEAT_EVENT_NAME: Option<&str> = None

```rust
/// 订阅表里**没有**的名字：`GameHeartbeat` 不在其中。
///
/// 这条是问题 (c) 的答案的一半：客户端连接层**既不订阅也不发送**心跳。
/// 佐证：全 `.rodata` 里 `game_heartbeat_event` 出现 **0 次**（只有 serde 侧的
/// `GameHeartbeatEvent` 结构体名，位于 `0x19ea9c`/`0x19f6a1`），而 `subscribe_to_event`
/// 的字符串分派器里也没有它 —— 即该事件在**这个构建**里没有名字分派入口。
```

### `L401–L404` — const MINIMAL_CLIENT_HANDSHAKE: &str = "NewConnectionRequest"

```rust
/// 给"想自己写客户端连原版服务端"的人：握手只需要发这一条。
///
/// 服务端回 `NewConnection{connection_id}` 之后，客户端**不再发任何东西**（除非玩家操作
/// 产生 `*_request_event`）。所以最小可连通客户端 = `NewConnectionRequest` + 空转读帧。
```

### `L407–L409`

```rust
// ---------------------------------------------------------------------------
// 6. 结构体布局（RefCell 里的那个 handler）
// ---------------------------------------------------------------------------
```

### `L411–L418` — struct HandlerField

```rust
/// `GraphwarClientConnectionHandler` 的字段偏移（arm64 观测；`self` = `RefCell` 值首址）。
///
/// 这张表是**从两边夹出来的**：`new` 只读不写（写它的三个参数），`connect`/`tick`/
/// `disconnect`/`forward_event` 各自用固定偏移访问，交叉后没有空洞。
///
/// `SocketAddr` 占 `0x08..0x28`（32 字节，`connect` 里 `ldur q0,[x19,#8]` +
/// `ldur q1,[x19,#0x18]` 原样拷进连接闭包，闭包再把 `x0` 本身当 `&SocketAddr`
/// 传给 `connect_timeout`）；变体 1 = `V6`（由 `backend` 侧构造时 `strh #1` 证实）。
```

### `L422–L423` — const CONNECTED: usize = 0x00
- Scope: `impl HandlerField`

```rust
/// `u32`：0/1，"已握手"标志（`handle_connected_to_server` 写 1；
/// `disconnect` 判 `==1`；`tick`/`forward_event` 只测 bit0）。
```

### `L425` — const CONNECTION_ID: usize = 0x04
- Scope: `impl HandlerField`

```rust
/// `u32`：服务端分配的 `connection_id`（`ldr w8,[x1,#8]` → `str`）。
```

### `L427` — const ADDR: usize = 0x08
- Scope: `impl HandlerField`

```rust
/// `SocketAddr`（32 字节，`::1` + 端口）。
```

### `L429` — const WEAK_SELF: usize = 0x28
- Scope: `impl HandlerField`

```rust
/// 自身弱引用。三个闭包入口调用 WeakCaller 前复制它。
```

### `L431` — const STREAM: usize = 0x30
- Scope: `impl HandlerField`

```rust
/// `Arc<Mutex<Option<GraphwarStreamBuffer>>>`——写帧走它，`None`（fd `-1`）= 没连上。
```

### `L433` — const EVENT_QUEUE: usize = 0x38
- Scope: `impl HandlerField`

```rust
/// `Rc<RefCell<GraphwarEventQueue>>`——发出去的帧先进这个队列。
```

### `L435–L436` — const MODULES: usize = 0x40
- Scope: `impl HandlerField`

```rust
/// 模块容器的 `Weak`（`tick` 里 `get_module_wk(&self+0x40)` 拿到
/// `GraphwarGameStateManager`）。
```

### `L438` — const STATE: usize = 0x48
- Scope: `impl HandlerField`

```rust
/// `Arc<Mutex<ConnectionState>>`。
```

### `L440` — const JOIN_HANDLE: usize = 0x50
- Scope: `impl HandlerField`

```rust
/// `Option<JoinHandle<()>>`（3 个字：`0x50`,`0x58`,`0x60`）。
```

### `L442` — const LATCH: usize = 0x68
- Scope: `impl HandlerField`

```rust
/// `bool`：状态机闩锁（`connect` 清零、`tick` 置 1）。
```

### `L444` — const SIZE: usize = 0x70
- Scope: `impl HandlerField`

```rust
/// 结构体总长（`+0x68` 之后还有一个字节，见 `RefCell` 对齐；`0x69` 向上对齐到 8）。
```

### `L448–L452` — struct MutexField

```rust
/// `Mutex` 内部的三个偏移（`std` 的 `sys::sync::Mutex` + `poison` + `data`）。
///
/// `get_connection_state`（arm64 `0x48ae24`）把这个布局逐字读出来了：
/// `+0x10` = `futex`（`ldaxr w9,[x19]`）、`+0x14` = `poison`（`ldrb w8,[x20,#0x14]`）、
/// `+0x15` = 数据首字节。
```

### `L461–L464` — const NO_STREAM_FD: i32 = -1

```rust
/// `Mutex<GraphwarStreamBuffer>` 里那个 `Option<TcpStream>` 的表示。
///
/// `TcpStream` 就是一个 `RawFd`（`i32`）；`Option` 用 `-1` 当 niche
/// （arm64 `0x48a9a4 cmn w0,#1`、`0x48a9b0 mov w8,#-1; str w8,[x21,#0x18]`）。
```

### `L467–L469`

```rust
// ---------------------------------------------------------------------------
// 7. 断线处理：三条路，同一个动作
// ---------------------------------------------------------------------------
```

### `L471–L480` — enum DisconnectCause

```rust
/// 本模块发现"连接没了"的三个入口，以及它们的共同动作。
///
/// | 入口 | 触发 | arm64 |
/// |---|---|---|
/// | `forward_event` | `write_event` 返回 `Err` | `0x48acc4 cbz x0` |
/// | `tick`（读循环） | `read_event` 返回 `Err` 且 `kind != WouldBlock` | `0x48b67c` |
/// | `disconnect` | 玩家主动断 | `0x48a8c8 cmp w8,#1` |
///
/// 主动断开会尝试外发并关闭流。已握手的连接读写失败时本地派发，
/// 不清流槽、握手标志和连接状态字节，后续 tick 仍然能读到 EOF。
```

### `L483` — `enum DisconnectCause`

```rust
/// 玩家调用 `disconnect()`：往外写一条断线事件，再关流、再置 0。
```

### `L485` — `enum DisconnectCause`

```rust
/// 写失败：本地派发断线事件。
```

### `L487` — `enum DisconnectCause`

```rust
/// 读到致命错误：本地派发断线事件。
```

### `L492` — fn writes_event_to_socket(self) -> bool
- Scope: `impl DisconnectCause`

```rust
/// 是否需要先把断线事件写进 socket。只有主动断线能写成功。
```

### `L497` — fn dispatches_locally(self) -> bool
- Scope: `impl DisconnectCause`

```rust
/// 是否把断线事件本地派发（`handle_server_remote_event`）。
```

### `L502` — fn resulting_state(self) -> ConnectionState
- Scope: `impl DisconnectCause`

```rust
/// 〔观测〕已握手连接的操作返回瞬间。游戏状态和传输状态独立。
```

### `L511–L513`

```rust
// ---------------------------------------------------------------------------
// 8. 自检（在 lib 里而不是 tests 里：这些是**布局常量**，写错了别的地方全错）
// ---------------------------------------------------------------------------
```

### `L515–L525`

```rust
// ===========================================================================
// 9. 函数体：7 条 F3（`fixtures/client_handler_anchors.tsv`）落成真函数
// ===========================================================================
//
// 判据（本轮 = T52 / `task-49`）：**每个函数能指到它自己的 `.eh_frame` FDE 范围**，
// 且函数体逐条对着该范围内的指令写。7 条全部 `观测` 档：
//   FDE 范围 = `addr_probe.py fde`；语义 = `addr_probe.py dis` 全文；
//   源行 = `addr_probe.py locs`（`panic::Location` 的 (file,line,col)）。
//
// 传输层泛型用于以可控的读写替换 TCP。客户端的统计观察器由订阅闭包持有，
// 连接处理器自身只含原版字段。读写错误和正常事件共用远端分发入口。
```

### `L547–L552` — trait Transport: PeekRead + Write

```rust
/// 传输层要的两件**只有 `TcpStream` 才做得到**的事（连接建立 + 置非阻塞）。
///
/// 二者在原版里都是 `std` 的 `TcpStream` 方法，被调者已定位：
/// `connect_timeout` = x86 `0x8f40a0`（`.rodata` 里有 `cannot set a 0 duration timeout`）、
/// `set_nonblocking` = x86 `0x8f44f0`（`0x45b102` 与 `0x438932` 两处 `call *[GOT]`）。
/// 做成 trait 只为让测试能替换（**我方差异**）。
```

### `L570–L576` — struct ConnectThreadEnv<S>

```rust
/// `connect()` 里 `thread::spawn` 那个 move 闭包的**环境**（= 它捕获的三个变量）。
///
/// 布局是**读出来的**，不是排的：闭包本体 `0x438880` 访问 `+0x20`/`+0x28` 取两个 `Arc`
/// （`0x4388ad mov r15,[rbx+0x28]`、`0x43894b mov r12,[rbx+0x20]`），`+0` 起 32 字节是
/// `SocketAddr`（`0x4388a0` 把它当 `&SocketAddr` 传给 `connect_timeout`）；
/// `connect` 摆环境的三条指令正是 `0x45a3df/0x45a3e3`（`movups` 两份 16 字节 → `rsp+0x20..0x40`）、
/// `0x45a3f1 mov [rsp+0x40],rax`（stream `Arc` → `+0x20`）、`0x45a3f6 mov [rsp+0x48],rcx`（state → `+0x28`）。
```

### `L579` — `struct ConnectThreadEnv<S>`

```rust
/// `+0x00`（32 字节）
```

### `L581` — `struct ConnectThreadEnv<S>`

```rust
/// `+0x20`
```

### `L583` — `struct ConnectThreadEnv<S>`

```rust
/// `+0x28`
```

### `L587–L588` — struct GraphwarClientConnectionHandler<S: Send>

```rust
/// `GraphwarClientConnectionHandler` 本体（字段偏移全部来自 arm64/x86 双侧交叉，
/// 见上文 [`HandlerField`]；本结构体只是把那张偏移表变成真字段）。
```

### `L591–L592` — `struct GraphwarClientConnectionHandler<S: Send>`

```rust
/// 〔推断〕握手后为 Some(id)，状态字在 +0，载荷在 +4。
/// 构造时 +4 在两份 ELF 上随预填值变化，在 Mac 上为 1。见验证文档 §89。
```

### `L594` — `struct GraphwarClientConnectionHandler<S: Send>`

```rust
/// `+0x08`：`SocketAddr`（32 字节）。
```

### `L596` — `struct GraphwarClientConnectionHandler<S: Send>`

```rust
/// `+0x28`：弱自句柄。原版构造返回时为隐含弱引用 + 自句柄 + 26 个闭包。
```

### `L598` — `struct GraphwarClientConnectionHandler<S: Send>`

```rust
/// `+0x30`：帧层，`None`（fd `-1`）= 没连上。
```

### `L600` — `struct GraphwarClientConnectionHandler<S: Send>`

```rust
/// `+0x38`：发件队列（`Rc<RefCell<..>>`：`0x459f90 cmp qword [r14+0x10],0` 是 RefCell 借用位）。
```

### `L602` — `struct GraphwarClientConnectionHandler<S: Send>`

```rust
/// `+0x40`：模块容器（`Weak`：`0x45a000` 把它交给 `get_module_wk`）。
```

### `L604` — `struct GraphwarClientConnectionHandler<S: Send>`

```rust
/// `+0x48`：连接状态机（`Mutex` 数据首字节在 `+0x15`）。
```

### `L606` — `struct GraphwarClientConnectionHandler<S: Send>`

```rust
/// `+0x50`：连接线程（3 个字）。
```

### `L608` — `struct GraphwarClientConnectionHandler<S: Send>`

```rust
/// `+0x68`：状态机闩锁（`connect` 清 0、`tick` 置 1）。
```

### `L613–L621` — fn new(
- Scope: `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S>`

```rust
/// 原版 `GraphwarClientConnectionHandler::new`（三平台唯一锚恢复）。
///
/// 逐指令语义（证据档：**观测/逐位**）：
/// 1. 在 `Rc<RefCell<Self>>` 中初始化全部字段：`connection_id = None`、
///    `addr`、`stream = None`、`event_queue`、`modules`、`state = Disconnected`、
///    `join_handle = None`、`latched = false`；
/// 2. 按精确二进制顺序向 `GraphwarEventHandler` 注册全部 26 条事件订阅：
///    先 `"connected_to_server_event"`（长度 25）、再 `"tick_event"`（长度 10），
///    最后循环注册 24 条 `FORWARDED_REQUEST_EVENTS`。
```

### `L651` — `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> > fn subscribe_to_events_event_handler(`

```rust
// 0x4599d0 → 0x3d1670 → 0x459950
```

### `L656` — `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> > fn subscribe_to_events_event_handler(`

```rust
// 0x459990 → 0x3d3250 → 0x459f20
```

### `L661` — `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> > fn subscribe_to_events_event_handler(`

```rust
// 0x4599b0 → 0x3d1670 → 0x459690，24 个事件共用同一类闭包。
```

### `L670–L686` — fn connect(&mut self)
- Scope: `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S>`

```rust
/// `GraphwarClientConnectionHandler::connect` —— **x86 `0x45a340`**
/// （FDE `0x45a340..0x45a55d`，`0x21d` 字节；唯一 Location `124:39`）。
///
/// 逐步指令：
/// ```text
/// 45a350 mov r15,[rdi+0x48]         ; self.state = Arc<Mutex<ConnectionState>>
/// 45a35f lock cmpxchg [r15+0x10],1  ; Mutex::lock（poison 位 +0x14、数据 +0x15）
/// 45a39b mov byte [r15+0x15],1      ; **ConnectionState = Connecting**
/// 45a3b3 xchg [r14],eax / 45a3b6    ; unlock（prev==2 时 45a4b8 futex wake）
/// 45a3bf mov byte [rbx+0x68],0      ; **latched = false**
/// 45a3c3 / 45a3d1 lock inc [..]     ; Arc::clone(self.stream) / Arc::clone(self.state)
/// 45a3df movups xmm0,[rbx+8]        ; 32 字节 SocketAddr
/// 45a3e3 movups xmm1,[rbx+0x18]
/// 45a41e call 0x439e80              ; std::thread::spawn（它自己 .expect("failed to spawn thread")，msg 长 0x16）
/// 45a43b cmp qword [rbx+0x50],0     ; 旧 JoinHandle 非空 ⇒ 先 drop（45a446 call 0x45fca0）
/// 45a44b mov [rbx+0x50],r12 …       ; self.join_handle = Some(handle)
/// ```
```

### `L688–L689` — `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> > fn connect(&mut self)`

```rust
// 0x45a350→0x45a3b9：state 锁里写 1 再解锁。全函数**唯一**一条 Location（124:39）
// 就挂在这次 `lock().unwrap()` 的 poison 分支上（0x45a49f `lea r8,slot 0x956d90`）。
```

### `L697` — `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> > fn connect(&mut self)`

```rust
// 0x45a41e call 0x439e80 = std::thread::spawn
```

### `L702–L725` — fn connect_thread(env: ConnectThreadEnv<S>) -> impl FnOnce() + Send
- Scope: `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S>`

```rust
/// `connect` 里那个 move 闭包的**本体** —— **x86 `0x438880`**
/// （FDE `0x438880..0x438ca2`，`0x422` 字节；Location `135,136,137,140`）。
///
/// 〔观测〕连接线程为捕获地址和两把锁的 move 闭包。这里用关联函数返回
/// 该闭包，便于单独检验捕获宽度。辅助函数的名字和边界属于复原端。
/// ① 它引用的 4 条 Location 全在连接线程体内（`135` `set_nonblocking` 的 expect、
///    `136`/`137` 两把锁的 unwrap、`140` 失败分支那把锁）；
/// ② 唯一取址点 `0x43b101` 落在 `std::thread::spawn` 机制函数 `0x43b070` 内；
/// ③ 环境布局 `{SocketAddr@+0, Arc<stream>@+0x20, Arc<state>@+0x28}` 与
///    `connect` 摆出来的环境逐字段相同；
/// ④ 它自己调 `0x8f40a0`（`TcpStream::connect_timeout`）并写 `ConnectionState` 2/3。
///
/// ```text
/// 4388a0 call *[0x9bafd0] → 0x8f40a0  ; connect_timeout(&env.addr, Duration{edx=0x1e, ecx=0})
/// 4388a6 cmp dword [rsp+0x18],1 / jne ; 1 = Err
/// ---- Ok 臂（源行 135..137）----
/// 438932 call *[0x9bafd8] → 0x8f44f0  ; set_nonblocking(true)
/// 438942 test rax,rax / jne 0x438ad0  ; Err ⇒ expect("Cannot set client tpc stream non-blocking")（0x29=41 字节）
/// 438992 edi=[r12+0x18] / cmp -1 / 43899c call close ; 旧 fd 先 drop
/// 4389ac mov [r12+0x18],ebp           ; stream 槽 = 新 fd
/// 438a0e mov byte [r15+0x15],2        ; **ConnectionState = Connected**
/// ---- Err 臂（源行 140）----
/// 4388ee mov byte [r15+0x15],3        ; **ConnectionState = Failed**
/// ```
```

### `L729` — inline: `stream.set_nonblocking(true).expect(MSG_SET_NONBLOCKING);`

```rust
// 135:61
```

### `L730` — inline: `*env.stream.lock().unwrap() = Some(GraphwarStreamBuffer::new(stream));`

```rust
// 136:40
```

### `L731` — inline: `*env.state.lock().unwrap() = ConnectionState::Connected;`

```rust
// 137:46
```

### `L734` — inline: `*env.state.lock().unwrap() = ConnectionState::Failed;`

```rust
// 140:46
```

### `L739–L753` — fn disconnect(&mut self)
- Scope: `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S>`

```rust
/// `GraphwarClientConnectionHandler::disconnect` —— **x86 `0x4592d0`**
/// （FDE `0x4592d0..0x459685`，`0x3b5` 字节；Location `150,156,157`）。
///
/// ```text
/// 4592eb cmp dword [rdi],1 / jne 0x4593a0  ; connected == 1 ?
/// 4592f4 mov eax,[rbx+4]                   ; connection_id
/// 4592f7/459304 lea rcx,[r15+1] / lea rax,[r15+7]  ; tag 0x8000…6、哨兵 0x8000…0
/// 459300 mov [rsp+0x30],eax                ; +0x20 = connection_id
/// 45930d…459324 lock [r12+0x10]            ; stream 锁（Location 150:71）
/// 45934e cmp dword [r12+0x18],-1 / je      ; Option<TcpStream> 为 None ⇒ 跳过
/// 459360 call 0x3d89e0                     ; write_event(&mut stream, &ev)
/// 45936c test rax,rax / 459371 call 0x45f160 ; Err 丢掉（`let _ =`）
/// 4593a0…4593ed                            ; stream 锁：close(fd)（call *0x9ba980）后 fd 写 -1
/// 459415…45944c                            ; state 锁（Location 157:39）：写 0
/// ```
```

### `L756` — `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> > fn disconnect(&mut self)`

```rust
// 0x4592f4..0x459308：合成 ConnectionRemoved{connection_id, reason: None}
```

### `L758` — `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> > fn disconnect(&mut self)`

```rust
// 150:71。主动关闭时只尝试一次，忽略写错误。
```

### `L762` — `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> > fn disconnect(&mut self)`

```rust
// 156:33 —— 0x4593de close(fd) / 0x4593ed `mov dword [r13+0x18],-1`：`*slot = None`
```

### `L764` — `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> > fn disconnect(&mut self)`

```rust
// 157:39 —— 0x45944c `mov byte [r14+0x15],0`：无条件写 Disconnected
```

### `L768–L770` — fn forward_event(&mut self, event: &GraphwarEvent)
- Scope: `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S>`

```rust
/// `GraphwarClientConnectionHandler::forward_event` —— **x86 `0x459690`**
/// （FDE `0x459690..0x459834`，`0x1a4` 字节；唯一 Location `255:67`）。
///
```

### `L772` — inline: `let mut guard = self.stream.lock().unwrap();`

```rust
// 255:67
```

### `L776` — inline: `self.dispatch(Self::connection_removed(connection_id));`

```rust
// 0x459735
```

### `L788–L792` — fn get_connection_state(&self) -> ConnectionState
- Scope: `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S>`

```rust
/// `GraphwarClientConnectionHandler::get_connection_state` —— **x86 `0x459840`**
/// （FDE `0x459840..0x459944`，`0x104` 字节；唯一 Location `161:39`）。
///
/// `0x45987e movzx eax,byte [r14+0x15]` —— 把 `Mutex<ConnectionState>` 的数据首字节
/// **原样**返回，**不做**合法性校验（写入点只有 4 个，见 [`ConnectionState`]）。
```

### `L794` — inline: `*self.state.lock().unwrap()`

```rust
// 161:39
```

### `L797–L811` — fn handle_connected_to_server(&mut self, event: &GraphwarEvent)
- Scope: `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S>`

```rust
/// `GraphwarClientConnectionHandler::handle_connected_to_server` —— **x86 `0x459950`**
/// （FDE `0x459950..0x459986`，`0x36` 字节；唯一 Location `249:18`）。
///
/// `boundary_audit` 把这条的真名写成 `...::panic_cold_explicit`，但 FDE 里**热路径也在**：
///
/// ```text
/// 459950 movabs rax,0x8000000000000007
/// 45995a cmp qword [rsi],rax / 45995d jne 0x45996c   ; 不是 ConnectedToServer ⇒ panic!
/// 45995f mov eax,dword [rsi+8]                        ; connection_id = 事件载荷 +8
/// 459962 mov dword [rdi],1                            ; self.connected = 1
/// 459968 mov dword [rdi+4],eax                        ; self.connection_id = id
/// 45996b ret
/// 45996c …lea rdi @0x1c0ee1 'explicit panic', esi=0xe, Location 249:18, ud2
/// ```
///
```

### `L814` — inline: `panic!("explicit panic");`

```rust
// 249:18
```

### `L816` — inline: `self.connection_id = Some(connection_id);`

```rust
// 0x459962 / 0x459968
```

### `L819–L852` — fn tick(&mut self)
- Scope: `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S>`

```rust
/// `GraphwarClientConnectionHandler::tick` —— **x86 `0x459f20`**
/// （FDE `0x459f20..0x45a335`，`0x415` 字节；Location `190,198,199,206`）。
///
/// 两段：**状态机**（闩锁门控，每个 `connect` 只动作一次）+ **读循环**（每帧把 socket 榨干）。
///
/// ```text
/// 459f34 cmp byte [rdi+0x68],0 / jne 0x45a054   ; 闩锁已置 ⇒ 整段跳过
/// 459f41 call 0x459840                          ; get_connection_state()
/// 459f46 cmp al,2 / jb 0x45a054                 ; <2（Disconnected|Connecting）⇒ 什么都不做
/// 459f51 cmp eax,2 / jne 0x459fc6               ; >2 ⇒ Failed 臂
/// ---- state == 2（Connected）----
/// 459f56 mov byte [rbx+0x68],1                  ; latched = 1
/// 459f5a..459f7e take JoinHandle → call 0x43aa80 ; join().expect("Failed to join connection thread.")（206:32）
/// 459f8c mov r14,[rbx+0x38]                     ; event_queue
/// 459f90 cmp qword [r14+0x10],0 / jne          ; RefCell 借用位（Location 190:34 = borrow_mut）
/// 459fa8 call 0x504430                          ; make_new_connection_request_event（写 "2."/“0”/"60"、tag 4）
/// 459fb7 call *[0x9bac80] → 0x3d3530            ; 事件入队 sink（add_event）
/// 459fc1 jmp 0x45a054
/// ---- state > 2（Failed）----
/// 459fc6 mov byte [rbx+0x68],1                  ; latched = 1
/// 459fca..459fee take JoinHandle → join（同上 206:32，**同一个 Location** ⇒ 尾部复制）
/// 45a000 call 0x46c7c0                          ; get_module_wk(&self.modules)（容器 Location 30:28）
/// 45a005 test rax,rax / je 0x45a223             ; unwrap（Location 198:119 —— 全函数唯一一处）
/// 45a016 cmp qword [rax+0x10],0 / jne          ; RefCell 借用位（Location 199:31 = borrow_mut）
/// 45a030 esi=7 / 45a035 call *[0x9bb0b8] → 0x4780c0 ; set_state(7)
/// ---- 两臂都落到这里 ----
/// 45a054 mov r14,[rbx+0x30] / 45a05f lock cmpxchg ; **try_lock**：抢占失败 45a065 jne epilogue 直接返回
/// 45a09f cmp dword [r14+0x18],-1 / je unlock     ; stream 为 None ⇒ 走
/// 45a0dc call 0x3d86a0                           ; read_event(&mut stream)
/// 45a0e9/45a0fc 与 0x8000…4a / 0x8000…4b 比较     ; Ok(None) ⇒ 退出循环；Err ⇒ 判 kind
/// 45a13f call 0x3e2830                           ; Ok(Some) ⇒ 派发后 jmp 回循环头
/// 45a151 call 0x447470 / 45a156 cmp al,0xd        ; io::Error::kind()==WouldBlock ⇒ 静默退出
/// 45a169 cmp byte [rbx],0                        ; 否则：仅当已握手才合成 ConnectionRemoved 派发
/// ```
```

### `L871` — inline: `.unwrap();`

```rust
// 198:119
```

### `L872` — inline: `manager.borrow_mut().set_state(GameState::Disconnected);`

```rust
// 199:31
```

### `L876–L877` — `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> > fn tick(&mut self)`

```rust
// 0x45a054..0x45a1db。争锁失败跳过本轮。分发在同一把锁内完成，
// 生成的本地事件要等当前订阅者返回后再由事件泵取出。
```

### `L884` — inline: `Ok(Some(event)) => self.dispatch(event),`

```rust
// 0x45a13f
```

### `L889` — inline: `self.dispatch(Self::connection_removed(connection_id));`

```rust
// 0x45a19c
```

### `L906–L911` — fn join_thread(&mut self)
- Scope: `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S>`

```rust
/// `tick` 的两处 `.expect("Failed to join connection thread.")` 是**同一个** `Location`
/// （`206:32`，`0x45a257` 与 `0x45a288` 都 `lea r8,slot 0x956cd0`）⇒ 源码里只有**一处**
/// `.expect`，被 LLVM 尾部复制到两条路径上。
///
/// ⇒ 它只能住在一个**被内联的小函数**里。**函数边界是推断**：arm64 未 strip 侧的 11 个
/// `FUNC` 里没有 `join_thread`（说明被完全内联，没有独立符号）。
```

### `L914` — `impl <S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> > fn join_thread(&mut self)`

```rust
// 0x459f5a `mov rax,[rbx+0x50]; mov qword [rbx+0x50],0` = `Option::take`
```

### `L915` — inline: `handle.join().expect("Failed to join connection thread.");`

```rust
// 206:32
```

### `L927` — static CONNECT_OK: AtomicBool = AtomicBool::new(false)
- Scope: `mod function_bodies_tests`

```rust
/// `connect_thread` 的 Ok 臂/Err 臂由这个开关选（原版由真 socket 决定）。
```

### `L932` — `mod function_bodies_tests > struct FakeSock`

```rust
/// 未消费的输入字节（帧层看到的"网络流"）。
```

### `L935` — `mod function_bodies_tests > struct FakeSock`

```rust
/// 写下去的字节（**共享**给测试，因为 disconnect 会把槽置 None）。
```

### `L937` — `mod function_bodies_tests > struct FakeSock`

```rust
/// `true` ⇒ 每次 `write` 都返回 Err（模拟已断）。
```

### `L989` — `mod function_bodies_tests > fn addr() -> SocketAddr`

```rust
// 测试用本机地址，与回放初始化使用的 IPv6 回环地址相同。
```

### `L1020–L1022` — fn handle_connected_to_server_writes_two_u32_on_tag7_only()
- Scope: `mod function_bodies_tests`

```rust
/// `0x45995a cmp qword [rsi],0x8000000000000007` + `0x459962/0x459968`：
/// tag 7 才写 `connected=1`(`+0x00`) 与 `connection_id`(`+0x04`)；否则 `0x45996c` 的
/// `panic!("explicit panic")`（Location 249:18，msg 长 `0xe`）。
```

### `L1031` — `mod function_bodies_tests > fn handle_connected_to_server_writes_two_u32_on_tag7_only()`

```rust
// 证据：边界审计的 `Location` 行 249 是 `panic!`，所以非 7 一定 panic
```

### `L1036` — `mod function_bodies_tests > fn handle_connected_to_server_writes_two_u32_on_tag7_only()`

```rust
// 失败那次不许改字段（panic 在写之前：0x45995d 跳走）
```

### `L1040` — fn connect_thread_maps_tcp_outcome_to_state_3_or_2()
- Scope: `mod function_bodies_tests`

```rust
/// `0x4388ee mov byte [r15+0x15],3`（Err 臂）与 `0x438a0e mov byte [r15+0x15],2`（Ok 臂）。
```

### `L1043` — `mod function_bodies_tests > fn connect_thread_maps_tcp_outcome_to_state_3_or_2()`

```rust
// Err 臂
```

### `L1062` — `mod function_bodies_tests > fn connect_thread_maps_tcp_outcome_to_state_3_or_2()`

```rust
// Ok 臂：先 set_nonblocking 再写 stream 槽再写 state=2
```

### `L1082–L1083` — `mod function_bodies_tests > fn shared_queue_forwards_original_bodies_with_both_version_strings()`

```rust
// tools/event_queue_oracle.py pumps these 26 events through 0x3d3630.
// The last two reach the pump but have no forwarding subscription.
```

### `L1125–L1126` — fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id()
- Scope: `mod function_bodies_tests`

```rust
/// `0x4592eb cmp dword [rdi],1` 决定要不要发事件；`0x45944c` 无条件写 0；
/// `0x4593ed mov dword [r13+0x18],-1` ⇒ 槽变 `None`。
```

### `L1129` — `mod function_bodies_tests > fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id()`

```rust
// connected == 1：发一条，然后槽 None + state 0
```

### `L1137` — `mod function_bodies_tests > fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id()`

```rust
// 帧层：2 字节大端长度 + 负载（`src/graphwar_stream_buffer.rs` §3 事实 1）
```

### `L1148` — `mod function_bodies_tests > fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id()`

```rust
// connected == 0：一个字节都不写（0x4592eb jne 直接跳到 0x4593a0）
```

### `L1156–L1157` — fn forward_event_dispatches_connection_removed_only_on_write_failure_while_connected()
- Scope: `mod function_bodies_tests > fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id()`

```rust
/// `0x459700 test rax,rax`（写成功）与 `0x459705 cmp byte [r14],0`（未握手）
/// 两条都**不**派发；只有"写失败 + 已握手"才 `0x459735 call 0x3e2830`。
```

### `L1181` — fn get_connection_state_returns_the_raw_byte()
- Scope: `mod function_bodies_tests > fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id()`

```rust
/// `0x45987e movzx eax,byte [r14+0x15]` —— **原样**返回，不做合法性映射。
```

### `L1196` — fn tick_idles_for_state_below_2()
- Scope: `mod function_bodies_tests > fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id()`

```rust
/// `0x459f46 cmp al,2 / jb`：状态 0/1 ⇒ 什么都不做（闩锁也不置）。
```

### `L1208–L1210` — fn tick_connected_branch_latches_once_and_queues_new_connection_request()
- Scope: `mod function_bodies_tests > fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id()`

```rust
/// state == 2（`0x459f51 cmp eax,2 / jne`）：闩锁置 1 + 入队一条
/// `NewConnectionRequest`（判别值 4，构造点 `0x504430` 写 `0x8000000000000004`）；
/// 第二次 tick 因闩锁**不再入队**（`0x459f34 cmp byte [rdi+0x68],0 / jne`）。
```

### `L1226` — fn tick_failed_branch_sets_game_state_once()
- Scope: `mod function_bodies_tests > fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id()`

```rust
/// 0x45a030。失败只触发一次，即使下一个 tick 之前已切回 Setup。
```

### `L1243–L1244` — fn tick_read_loop_dispatches_frames_until_pending()
- Scope: `mod function_bodies_tests > fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id()`

```rust
/// `0x45a0dc call 0x3d86a0` 的读循环：完整帧 ⇒ 派发并继续；
/// `0x8000…4a`（Ok(None)）⇒ 退出（`0x459f46` 那条 `cmp al,2` 无关，见 tick）。
```

### `L1249` — inline: `h.latched = true;`

```rust
// 只看读循环（闩锁已在别的测试里覆盖）
```

### `L1250` — `mod function_bodies_tests > fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id() > fn tick_read_loop_dispatches_frames_until_pending()`

```rust
// 两整帧 + 一个只有**头**的残帧（帧层会把残帧判成 Pending）
```

### `L1256` — inline: `rx.extend_from_slice(&(9u16).to_be_bytes());`

```rust
// 头到了、身子没到 ⇒ Pending
```
