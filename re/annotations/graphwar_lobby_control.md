# Reverse-Engineering Annotations: `src/graphwar_lobby_control.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_lobby_control.rs`)
- **Current location**: `src/graphwar_lobby_control.rs`
- **Migrated comment lines**: 46 full-line comments (28 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L3`

```rust
//! 大厅控制器。`tools/lobby_control_oracle.py` 运行两个原版构造器、按钮表中实际注册的闭包及清表循环。
//! 引擎节点查询、句柄检查、借用与 Godot 调用为记录桩。偏移相对于控制器值。
//! 地址一律 ELF vaddr。
```

### `L5–L33`

```rust
//! ## 1. 函数清单（Linux 字节数取自 FDE，三个方法仅 `new` 有 panic 锚）
//!
//! | 函数 | x86 vaddr / 字节 | arm64 vaddr / 字节 | 源码行 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `new` | `0x3ef990` / 1757 | `0x423de4` / 1624 | 28/29/30/42/47/52 | 取 3 个节点 + 注册 2 个回调 + 立刻调一次 `show_local_button` | 观测 |
//! | `show_local_button` | `0x3ef5f0` / 456 | `0x4237e0` / 768 | — | 本地按钮按下：`set_pressed(true/false)` + `lan_vbox.set_room_source(false)` | 观测 |
//! | `show_global_button` | `0x3ef7c0` / 456 | `0x423ae0` / 772 | — | 全球按钮按下：`set_pressed(false/true)` + `lan_vbox.set_room_source(true)` | 观测 |
//!
//! x86 侧 6 条 `panic::Location`（`:28:122/:29:124/:30:110/:42:37/:47:37/:52:23`）
//! **全部落在 `0x3ef990` 一个函数体内**。无 panic 的两个按钮方法仍是独立函数。
//! Linux `0x3efd4b` 直调本地方法。闭包 `0x3f0090` / `0x3f0070` 分别向
//! `WeakCaller::call_0` 传入本地和全球方法地址。`tools/weak_caller_oracle.py`
//! 从闭包执行到按钮写入、来源标志和清表调用，Godot 绑定和清表内部为桩（**观测**）。
//!
//! ## 2. 构造与按钮回调（观测）
//!
//! `0x523c20 / 0x418d78` 分配 120 B。控制器值从分配首址 +24 开始。
//! 控制器 +0 为自身弱引用，+8 为传给三个节点查找的 16 B 句柄。
//! +24、+48、+72 分别是 Local、Global、列表句柄。两枚按钮的订阅向量
//! 从各自 +56 开始，+72 为长度。先后追加两个 16 B 的闭包对象，保留旧订阅。
//! Linux `0x3efd4b` 和 Android `0x42413c` 在返回前调用一次 Local。
//!
//! Linux `0x3f0090 / 0x3f0070` 和 Android `0x42443c / 0x424468` 的回调
//! 通过 `WeakCaller::call_0` 独占借用控制器。先更新两枚按钮，再借用列表。
//! 列表 +104 的标志变化时先改值，然后遍历 +56 的表，逐行 `queue_free`
//! 并从表中移除。重复点击同一来源仍更新按钮，已有行保持不动。
//!
//! 〔推断〕构造入参沿用节点查找器的 `Gd<Node>`。字段的原始拼写未知。
//! 原版缺节点时走失败分支，复原端允许空测试场景跳过挂载。
```

## Item & Inline Reverse-Engineering Comments

### `L35` — const NODE_SHOW_LOCAL: &str = "ShowLocalButton"

```rust
/// 节点名：本地大厅按钮。
```

### `L37` — const NODE_SHOW_GLOBAL: &str = "ShowGlobalButton"

```rust
/// 节点名：全球大厅按钮。
```

### `L39` — const NODE_LAN_VBOX: &str = "GraphwarLanVBox"

```rust
/// 节点名：LAN 列表容器。
```

### `L42` — const SHOW_LOCAL_OFFSET: usize = 0x18

```rust
/// `ShowLocalButton` 在 `self` 里的偏移。
```

### `L44` — const SHOW_GLOBAL_OFFSET: usize = 0x30

```rust
/// `ShowGlobalButton` 在 `self` 里的偏移。
```

### `L46` — const LAN_VBOX_OFFSET: usize = 0x48

```rust
/// `GraphwarLanVBox` 在 `self` 里的偏移。
```

### `L49` — const BUTTON_CALLBACKS_OFFSET: usize = 0x48

```rust
/// 按钮回调表在按钮对象里的偏移（`Vec<Box<dyn FnMut(&str)>>`，元素 16 字节）。
```

### `L51` — const LAN_ROW_STRIDE: usize = 0x30

```rust
/// LAN 列表行的步长（`mov w9, #0x30`）。
```

### `L59` — trait LobbyControlHost: Clone + 'static

```rust
/// 三种节点操作的边界。实机直接使用 Gd，测试可记录原版探针截取的 Godot 调用。
```

### `L72–L73` — struct GraphwarLobbyControl<H: LobbyControlHost>

```rust
/// Linux `0x523c20` 与 Android `0x418d78` 构造的 96 B 值。
/// 偏移从 `Rc<RefCell<_>>` 的三个头部字之后起算。来源和房间行都只归列表所有。
```

### `L84` — fn new(scope: H) -> Option<Rc<RefCell<Self>>>
- Scope: `impl <H: LobbyControlHost> GraphwarLobbyControl<H>`

```rust
/// Linux `0x3ef990`、Android `0x423de4`。未挂完整场景时允许调用方跳过挂载。
```

### `L117` — fn show_local_button(&mut self)
- Scope: `impl <H: LobbyControlHost> GraphwarLobbyControl<H>`

```rust
/// Linux `0x3ef5f0`、Android `0x4237e0`。同源也会写两枚按钮。
```

### `L124` — fn show_global_button(&mut self)
- Scope: `impl <H: LobbyControlHost> GraphwarLobbyControl<H>`

```rust
/// Linux `0x3ef7c0`、Android `0x423ae0`。两个方向都先写 Local。
```
