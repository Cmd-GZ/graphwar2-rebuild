# Reverse-Engineering Annotations: `src/_scaffold/server_broker_request_connection.rs`

- **Baseline source**: `master @ 670cee9f` (`src/_scaffold/server_broker_request_connection.rs`)
- **Current location**: `src/server_broker_request_connection.rs (promoted from src/_scaffold/; re-exported by re/scaffold/server_broker_request_connection.rs)`
- **Migrated comment lines**: 6 full-line comments (4 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L2`

```rust
//! 目录浏览连接的服务端。Windows DLL 2.0.60 具有独立的读取入口。
//! 客户端仍在 Android 同名模块中。这里遵循仓库的 Broker 服务端目录约定。
```

## Item & Inline Reverse-Engineering Comments

### `L10` — struct ServerBrokerRequestConnectionServer<S = TcpStream>

```rust
/// 〔观测〕PE 0x1ab7e0..0x1ab815 把地址、流、连接时间作为表值传给 insert。
```

### `L19` — fn send_event(&mut self, event: &GraphwarEvent) -> io::Result<()>
- Scope: `impl <S: Write> ServerBrokerRequestConnectionServer<S>`

```rust
/// 〔观测〕PE 0x1ab0b0 与客户端 send_event 共享入口。
```

### `L26–L27` — fn read_event(&mut self) -> Option<Option<GraphwarEvent>>
- Scope: `impl <S: PeekRead> ServerBrokerRequestConnectionServer<S>`

```rust
/// 〔观测〕PE 0x1ab4c0 一次只调用一次 read_event。0x1ab4fb 将 WouldBlock
/// 折到空帧，0xf96da/0xf987e 分别检查移除与保留。嵌套 Option 是类型推断。
```
