# Reverse-Engineering Annotations: `src/server_broker_request_connection.rs`

- **Baseline source**: `master @ 670cee9f` (`src/server_broker_request_connection.rs`)
- **Current location**: `src/server_broker_request_connection.rs`
- **Migrated comment lines**: 43 full-line comments (27 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L16`

```rust
//! `ServerBrokerRequestConnectionClient` 是全局房间目录的 TCP 客户端。
//!
//! **观测**。Android 唯一独立方法 `process`（`0x3ea0cc`）由处理器 `0x48a150` 调用，
//! Linux 对应 `0x4589e1 → 0x3e5a80`。`tools/broker_events_oracle.py` 从 Linux
//! 处理器进入，保留原版帧读取、反序列化、事件循环、哈希表读写和断线清表。
//!
//! * `0x3e5ab3` 对接收者加 `0x30`，把这一处传给 `GraphwarStreamBuffer::read_event`。
//! * `0x3e5ae0..0x3e5b2d` 追加 72 字节事件。`0x3e5bba` 把栈内的 Vec 移入返回区，
//!   Android `0x3ea1d8..0x3ea1e4` 同形。调用方比较容量和 `1 << 63` 来判空。
//! * `0x3e5bae` / `0x3ea1c8` 对 WouldBlock 单独处理。其它读错误丢弃本批，
//!   调用方再锁一次并取走连接。返回类型 `Option<Vec<GraphwarEvent>>` 为**推断**。
//!
//! ELF 上的构造内联在处理器线程体。Linux `0x437e34..0x437feb`、Android `0x48e404..0x48e538`
//! 设非阻塞、取时间、写版本帧、安装连接。`tools/broker_lifetime_oracle.py`
//! 核对了地址原样存入 Arc 分配块 `+40`、fd 存入 `+72`，客户端本体始于 `+24`。
//! Linux 版本首帧另由 `tools/broker_cli_probe.py` 采集。
```

### `L18–L19`

```rust
//! Windows x64 `new`（0x1ab0c0）接收已连接的流与地址，`send_event`（0x1ab0b0）
//! 与服务端发送方法同址。服务端的单次读取见 `_scaffold/server_broker_request_connection.rs`。
```

## Item & Inline Reverse-Engineering Comments

### `L29–L32` — const CONNECT_TIMEOUT_SECS: u64 = 60

```rust
/// Broker TCP 连接超时（秒）。
///
/// 档位：**逐位**（Linux 与 Android arm64 2.0.60 `GraphwarServerBrokerHandler::start` 线程体
/// 均向 `TcpStream::connect_timeout` 传入 60 秒）。
```

### `L35–L37` — const MODULE_PATH: &str = "graphwarrust::server_broker_request_connection"

```rust
/// 模块路径（`.symtab` 的 mangled 前缀），用于交叉查证。
///
/// 档位：**观测**（arm64 `_ZN12graphwarrust32server_broker_request_connection…`）。
```

### `L40` — const TYPE_NAME: &str = "ServerBrokerRequestConnectionClient"

```rust
/// 类型名。档位：**观测**（同上）。
```

### `L43` — const PROCESS_ARM64: u64 = 0x3ea0cc

```rust
/// 本模块唯一的函数名与其 arm64 地址 / 字节数。档位：**观测**（`.symtab`）。
```

### `L45` — const PROCESS_ARM64_SIZE: usize = 688

```rust
/// `process` 的 arm64 字节数。
```

### `L47` — const PROCESS_X86: u64 = 0x3e5a80

```rust
/// `process` 的 x86 地址。档位：**观测**（Linux `0x4589e1` 与 Android `0x48a150` 同源调用）。
```

### `L49` — const PROCESS_X86_SIZE: usize = 816

```rust
/// `process` 的 x86 对齐跨度（实际 FDE 到 `0x3e5dad`，813 字节）。
```

### `L52` — const MSG_NONBLOCKING: &str = "Cannot set non-blocking"

```rust
/// `set_nonblocking` 失败时的消息，23 字节。档位：**逐位**（x86 `.rodata 0x1bfa0a`）。
```

### `L55–L57` — const LOC_CONNECT: (&str, u32, u32) = ("src/server_broker_request_connection.rs", 66, 42)

```rust
/// 连接用的 `Location`：本模块里唯一被引用的一条（`src 0` 个锚即由此而来）。
///
/// 档位：**观测**（arm64 `.data.rel.ro` 槽 `0x84e588`，被 `0x48e130` 引用）。
```

### `L60–L61` — struct ServerBrokerRequestConnectionClient<S = TcpStream>

```rust
/// 时间、地址和帧层在 Linux / Android 64 位客户端中的偏移为 0、16、48。
/// 泛型只用于向同一个读循环喂入可控的非阻塞字节流。
```

### `L74` — fn new(stream: S, peer_addr: SocketAddr) -> Self
- Scope: `impl <S: ServerStream> ServerBrokerRequestConnectionClient<S>`

```rust
/// PE 0x1ab0dc..0x1ab101。调用方建立连接。此处只装配非阻塞流、地址和时间。
```

### `L86` — fn send_event(&mut self, event: &GraphwarEvent) -> io::Result<()>
- Scope: `impl <S: Write> ServerBrokerRequestConnectionClient<S>`

```rust
/// Linux 0x437ef8 直接调用帧层。PE 0x1ab0b0 转发到 0xe7c40。
```

### `L93–L94` — fn process(&mut self) -> Option<Vec<GraphwarEvent>>
- Scope: `impl <S: PeekRead> ServerBrokerRequestConnectionClient<S>`

```rust
/// 这一轮能读到的事件。半帧、反序列化失败或 WouldBlock 都让出当前帧。
/// 硬错误（含 EOF）返回 None，此前取出的事件也不交给房间表。
```

### `L103` — `impl <S: PeekRead> ServerBrokerRequestConnectionClient<S> > fn process(&mut self) -> Option<Vec<GraphwarEvent>>`

```rust
// 0x3e5bf4..0x3e5c6c。硬错误走 stdout，仍丢弃本批事件。
```

### `L115` — const VERSION: &str = "2.0.60"

```rust
/// 默认版本串。档位：**逐位**（`0x4693c0` 里 `mov w9,#0x2e32`=`"2."`、`mov w9,#0x3036`=`"60"`）。
```

### `L147` — `mod tests > fn identity_constants()`

```rust
// arm64 / x86 的尺寸比在闸内（0.61–1.19）
```
