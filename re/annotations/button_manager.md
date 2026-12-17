# Reverse-Engineering Annotations: `src/button_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/button_manager.rs`)
- **Current location**: `src/button_manager.rs`
- **Migrated comment lines**: 32 full-line comments (21 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L8`

```rust
//! 对全树的 GraphwarButton 订阅普通命令。两个管理器均由 GraphwarRootNode::ready
//! 装配，0x3a36b5..0x3a3936 是内联的普通管理器，随后在 0x3a3a7d 调用
//! FunctionButtonManager::new。指针分别写到根节点 +0x16b8 和 +0x16c0。
//!
//! 观测：0x3a37be 调用 find_buttons，0x3a38ab 将 vtable 0x951608 放入按钮。
//! +24 的 FnOnce (0x3b70b0) 在派发后释放捕获的 Rc，+32 的 FnMut (0x3aae60)
//! 借用后继续保留。两者都转调管理器的回调，根节点安装的是 0x3a5660。
//! 0x3a56de 把字符串副本写入命令通道。见 tools/function_button_oracle.py。
```

## Item & Inline Reverse-Engineering Comments

### `L13` — struct Func

```rust
/// 一个源级函数在两侧的落点。
```

### `L16` — `struct Func`

```rust
/// arm64 2.0.60 的源级真名（`None` = 该臂无独立符号，被内联了）。
```

### `L18` — `struct Func`

```rust
/// arm64 2.0.60 地址（`None` = arm64 侧也没有独立符号）。
```

### `L20` — `struct Func`

```rust
/// arm64 字节数。
```

### `L22` — `struct Func`

```rust
/// x86-64 目标的 ELF 虚地址。
```

### `L24` — `struct Func`

```rust
/// x86 字节数。
```

### `L26` — `struct Func`

```rust
/// 判据。
```

### `L30` — const FUNCTIONS: [Func; 3] = [

```rust
/// 本模块的 3 条落点。
```

### `L58–L60` — const LOCATIONS: [(u32, u32, u32, u32); 3] = [

```rust
/// `src/button_manager.rs` 的全部 `panic::Location`：**3 个**。
///
/// 字段：`(line, col, Location 结构体地址, 引用它的函数)`。
```

### `L67` — const LOCATION_29_SECOND_FUNCTION: u32 = 0x003b_70b0

```rust
/// `:29:26` 那个 Location 还出现在第二个函数里（同一个槽）。
```

### `L70` — const NEW_CALLER: u32 = 0x003a_2e10

```rust
/// 包含内联构造段的 GraphwarRootNode::ready。
```

### `L73` — const FUNCTION_BUTTON_MANAGER_NEW: u32 = 0x003f_0270

```rust
/// 同一 ready 中随后调用的函数按钮管理器构造函数。
```

### `L76` — const FIND_BUTTONS_MONOMORPHIZATIONS: usize = 2

```rust
/// `find_buttons` 这一族在两侧的**单态化份数**：2（`ButtonManager` 与 `FunctionButtonManager` 各一份）。
```

### `L79` — const FIND_BUTTONS_PAIRS: [(u32, &str); 2] = [

```rust
/// 两份 `find_buttons` 的对应地址（arm64）。
```

### `L85` — fn find_buttons_arm64(module: &str) -> Option<u32>

```rust
/// 按模块名取那份 `find_buttons` 的 arm64 地址（两处单态化）。
```

### `L93` — fn func(name: &str) -> Option<&'static Func>

```rust
/// 按名字查一条。
```

### `L98` — fn by_x86(addr: u32) -> Option<&'static Func>

```rust
/// 按 x86 虚地址查一条。
```

### `L103` — fn size_ratio(f: &Func) -> Option<f64>

```rust
/// x86 与 arm64 的字节数比值（arm64 无符号时 `None` —— 比值闸不适用）。
```

### `L111` — trait ButtonTree: Sized

```rust
/// Godot 的子节点列表与 owned_cast。测试可替换节点句柄，递归仍由管理器执行。
```

### `L131–L132` — fn find_buttons(&mut self, root: impl ButtonTree<Button = B>)
- Scope: `impl <B: ButtonHandle> ButtonManager<B>`

```rust
/// 0x3aaca0。0x3a37be 在管理器已分配并独占借用时传入载荷首址。
/// 只检查后代，即使命中按钮也会继续遍历它的子节点。
```

### `L142` — fn new(root: impl ButtonTree<Button = B>, send: Subscriber) -> Rc<RefCell<Self>>
- Scope: `impl <B: ButtonHandle> ButtonManager<B>`

```rust
/// GraphwarRootNode::ready 内联段 0x3a36b5。先完整收集，再按相同顺序追加订阅。
```
