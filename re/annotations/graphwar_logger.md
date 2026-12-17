# Reverse-Engineering Annotations: `src/graphwar_logger.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_logger.rs`)
- **Current location**: `src/graphwar_logger.rs`
- **Migrated comment lines**: 19 full-line comments (12 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L9`

```rust
//! 调试日志服务。原版 Linux 2.0.60 与 Android 2.0.60 的入口分别为
//! `new` 0x44dd60 / 0x45bce0、`log` 0x44dcf0 / 0x45bc5c、`process` 0x44e390 / 0x45c208。
//!
//! 〔观测〕前 24 字节是三字长元素的 Vec，+24 是 tiny_http::Server。
//! 0x44e4f5..0x44e612 顺序拼接字符串，每个元素后写一个 LF，未修改原 Vec。
//! 〔推断〕元素取 String。Android 的 RawVec<OsString>::grow_one 同时可供
//! 等布局实例共用，单凭扩容入口无法确认泛型。见 tools/logger_oracle.py。
//!
//! 〔观测〕原版监听全部 IPv4 接口。/log 可能包含用户本机路径，未见鉴权。
```

## Item & Inline Reverse-Engineering Comments

### `L22` — static GLOBAL_LOGGER: RefCell<Option<Rc<RefCell<GraphwarLogger>>>> = RefCell::new(None)

```rust
/// Linux 0x3a2854..0x3a2868 复制强引用。Mac v0 给出 LocalKey 的完整类型。
```

### `L26` — fn set_global_logger(logger: Rc<RefCell<GraphwarLogger>>)

```rust
/// 2.0.60 Mac v0 标明 set_global_logger::{closure#0}，Linux 0x3b6c70。
```

### `L31` — fn clear_global_logger()

```rust
/// Drop the engine thread's strong reference before the extension is unloaded.
```

### `L37` — fn log_global(message: &str)

```rust
/// Linux 0x3b6b20。外层读取和内层写入分别检查，借用冲突不排队重试。
```

### `L59` — fn new(port: u16) -> Self
- Scope: `impl GraphwarLogger`

```rust
/// 0x44dd98、0x44dfab。端口为 0 或首选端口占用时由系统分配。
```

### `L70` — fn log(&mut self, line: String)
- Scope: `impl GraphwarLogger`

```rust
/// 调用方决定时间戳、文件和行号。这里原样保存一条消息。
```

### `L75` — fn process(&mut self)
- Scope: `impl GraphwarLogger`

```rust
/// 0x44e3b5、0x44e406 两个 try_recv。发送出错仍继续取请求。
```

### `L91` — fn lines(&self) -> &[String]
- Scope: `impl GraphwarLogger`

```rust
/// 复原端检查用。HTTP 读取不会清空或移动这些行。
```

### `L120–L121` — `mod tests > fn thread_slot_conflicts_and_replacement()`

```rust
// The Linux trace supplies both borrow flags. An instance-only test
// would miss the outer slot and the thread-local strong reference.
```
