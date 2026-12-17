# Reverse-Engineering Annotations: `src/graphwar_server_connection_handler.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_server_connection_handler.rs`)
- **Current location**: `src/graphwar_server_connection_handler.rs`
- **Migrated comment lines**: 46 full-line comments (40 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L6`

```rust
//! 服务端第 3 槽。Linux `0x4500c0` 依次安装 20 个管理器，`0x5229d0` 为本类型
//! 分配 152 B（计数及借用位 24 B + 数据 128 B）。`0x450810..0x450f29` 登记 43 项。
//! 连接表保存完整 SocketAddr 和流，第二张表只在收到消息后写入 tick。
//! 〔观测〕`tools/server_connection_oracle.py` 从线程入口运行到端口通知前，
//! 继续执行队列、原版帧读写和回调。地址为 Linux ELF vaddr。
//! 〔观测〕Mac 两架构给出 ConnectionInfo 类型名。其字段拼写未知，测试传输与对拍辅助见 _scaffold。
```

## Item & Inline Reverse-Engineering Comments

### `L27` — const MODULE: &str = "graphwar_server_connection_handler"

```rust
/// 原版模块名（arm64 `.symtab` 里的 `graphwarrust::graphwar_server_connection_handler`）。
```

### `L30` — const SOURCE_FILE: &str = "src/graphwar_server_connection_handler.rs"

```rust
/// `panic::Location` 里逐字节出现的源文件名 —— 与 `MODULE` 同名，就是 §1 那六条的证据侧。
```

### `L33` — enum Link

```rust
/// 与真二进制对照的锚定强度（判据同 `fixtures/name_to_addr.tsv`）。
```

### `L36` — `enum Link`

```rust
/// 双向唯一 `(file,line,col)` 锚。
```

### `L38` — `enum Link`

```rust
/// 无直接一对一锚，但按「一个名字只对应一个地址」消去后只剩一个候选。
```

### `L40` — `enum Link`

```rust
/// 该函数不引用任何 `Location`，名字无法落地（纯胶水/纯内联）。
```

### `L44–L46` — struct Func

```rust
/// 一个已归属的函数（**证据行**，不是行为实现）。
///
/// arm64 一列取自 Android 2.0.60 的 .symtab，地址均为 ELF vaddr。
```

### `L50` — `struct Func`

```rust
/// x86 steam 2026-08-28 构建的 ELF vaddr（RVA）。
```

### `L53` — `struct Func`

```rust
/// `fixtures/name_to_addr_v2.tsv` 记的第一个 `(line, col)` 锚。
```

### `L55` — `struct Func`

```rust
/// `fixtures/boundary_audit.tsv` 里该函数落在本文件的锚点行数。
```

### `L60` — const FUNCTIONS: &[Func] = &[

```rust
/// 有 Linux panic::Location 锚的六个入口。构造还包括 0x5229d0 和调用侧的订阅登记。
```

### `L112` — const SUBSCRIPTIONS: [Event; 43] = [

```rust
/// 登记顺序来自 0x450810..0x450f29。第 7 项起共用 0x45ac90。
```

### `L159` — const CONNECTION_TIMEOUT: u32 = 600

```rust
/// 0x45b5b0。与时钟模块 +64 的 u32 tick 使用相同单位。
```

### `L162` — trait ServerListener: 'static

```rust
/// 保持实际传输为标准库类型。集成测试可在相同读写循环下注入分段字节流。
```

### `L202–L203` — struct ConnectionInfo<S = TcpStream>

```rust
/// Mac HashMap<u32, graphwar_server_connection_handler::ConnectionInfo>。
/// Linux 0x45b1a9..0x45b1e6 将完整 SocketAddr 和流一起传给 insert。
```

### `L210` — struct GraphwarServerConnectionHandler<L: ServerListener = TcpListener>

```rust
/// Linux 0x5229d0。下列偏移从 RefCell 数据区算，RcInner 地址再加 24。
```

### `L214` — `struct GraphwarServerConnectionHandler<L: ServerListener = TcpListener>`

```rust
/// +8，0x45a5ee 每桶 40 B，键在 +0，流在 +36。
```

### `L216` — `struct GraphwarServerConnectionHandler<L: ServerListener = TcpListener>`

```rust
/// +56，0x45b48f 收到完整帧后写键值各 4 B。
```

### `L226` — fn new(
- Scope: `impl <L: ServerListener> GraphwarServerConnectionHandler<L>`

```rust
/// 0x450727..0x4507f2 读监听端口，创建循环弱引用，再设置非阻塞。
```

### `L257–L258` — fn subscribe_to_events_event_handler(&self, handler: &mut GraphwarEventHandler)
- Scope: `impl <L: ServerListener> GraphwarServerConnectionHandler<L>`

```rust
/// Android 0x48c210..0x48c32c 有六个订阅闭包入口，Linux 六个虚表调用点
/// 为 0x45ac70、0x45ac90、0x45acb0、0x45acd0、0x45acf0、0x45ad10。
```

### `L265–L266` — `impl <L: ServerListener> GraphwarServerConnectionHandler<L> > fn subscribe_to_events_event_handler(&self, handler: &mut GraphwarEventHandler)`

```rust
// 0x956f50..0x957018。每张表只捕获自身 Weak，方法地址写在闭包体内。
// 两个定向转发槽同码，最后一张表供余下 37 条注册共用。
```

### `L286–L287` — fn get_client_id(&self) -> Option<u32>
- Scope: `impl <L: ServerListener> GraphwarServerConnectionHandler<L>`

```rust
/// PE 0x19f6b0，Linux 0x4523a5..0x4523f8 内联到关卡命令。
/// 按哈希表迭代顺序取首个占用桶的键。连接表为空时返回 None。
```

### `L309` — fn forward_event(&mut self, event: &GraphwarEvent)
- Scope: `impl <L: ServerListener> GraphwarServerConnectionHandler<L>`

```rust
/// 0x45a560。每个流都尝试写一次。失败只向同一队列追加 6，不在遍历中删表。
```

### `L323` — fn forward_connection_specific_event(&mut self, event: &GraphwarEvent)
- Scope: `impl <L: ServerListener> GraphwarServerConnectionHandler<L>`

```rust
/// 0x45aab0。5 / 10 取事件 +8 的连接号，6 取 +32。查不到时不写也不排入断线。
```

### `L339` — fn handle_connection_removed_event(&mut self, event: &GraphwarEvent)
- Scope: `impl <L: ServerListener> GraphwarServerConnectionHandler<L>`

```rust
/// 0x45a7b0。先发带原始原因的 6，再关闭流，删除时间和地址记录。地址封禁保留。
```

### `L355–L356` — fn handle_clear_bans_request_event(&mut self, _event: &GraphwarEvent)
- Scope: `impl <L: ServerListener> GraphwarServerConnectionHandler<L>`

```rust
/// 0x45a6b0。只清地址集合，保留连接到地址的映射。
/// 0x45ad10 经 0x3d21b0 传入事件。此方法不读载荷，也不校验标签。
```

### `L361` — fn handle_ban_connection_request_event(&mut self, event: &GraphwarEvent)
- Scope: `impl <L: ServerListener> GraphwarServerConnectionHandler<L>`

```rust
/// 0x45ad30。两枚 u32 都是连接号。先查玩家，再查房主。缺少房主时仍插入。
```

### `L379–L380` — fn tick(&mut self)
- Scope: `impl <L: ServerListener> GraphwarServerConnectionHandler<L>`

```rust
/// 0x45b020。同一轮先接收新连接，再逐流读到帧不完整或 WouldBlock，最后扫描超时。
/// 使用时钟模块的读数。帧中即便没有可执行的请求，只要成功读入事件也会刷新时间。
```

### `L400` — `impl <L: ServerListener> GraphwarServerConnectionHandler<L> > fn tick(&mut self)`

```rust
// 0x45b3a1..0x45b3ed。保留 Rc 到本流读完，取完刻立刻释放 Ref。
```

### `L411` — `impl <L: ServerListener> GraphwarServerConnectionHandler<L> > fn tick(&mut self)`

```rust
// 0x45b4b8..0x45b4fd。读错误经同一上行分派入口，不刷新时间。
```

### `L428` — `impl <L: ServerListener> GraphwarServerConnectionHandler<L> > fn tick(&mut self)`

```rust
// 0x45b541。即使本轮一个连接也没有，仍查一次时钟。
```

### `L431` — `impl <L: ServerListener> GraphwarServerConnectionHandler<L> > fn tick(&mut self)`

```rust
// 0x45b579 比较连接表长度，0x45b62e..0x45b632 用 32 位加法和无符号严格大于。
```
