# Reverse-Engineering Annotations: `src/function_button_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/function_button_manager.rs`)
- **Current location**: `src/function_button_manager.rs`
- **Migrated comment lines**: 38 full-line comments (22 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L9`

```rust
//! 函数输入按钮管理器。Linux ELF 上 0x3a2e10 GraphwarRootNode::ready 在
//! 0x3a399a 查找 PlayScreen，0x3a3a7d 调用 0x3f0270。普通 ButtonManager
//! 已在场景全树订阅，函数管理器追加第二个回调。两个 Rc 分开保存。
//!
//! 观测：0x3f00b0 只对后代做 GraphwarButton 的 owned_cast，命中后仍递归。
//! 0x3f0390 每颗按钮捕获一份强引用，按钮 +56 订阅表中的 vtable 为 0x954f98。
//! 其 +32 是 0x3f06b0，向输入框派发八种操作，或同步转给后端，或忽略。
//! bind_mut 附近的 assert_eq! 比较借用守卫中的值（例如 0x3f071a）。
//! 参见 tools/function_button_oracle.py 与 tools/function_button_live.py。
```

## Item & Inline Reverse-Engineering Comments

### `L15` — struct Func

```rust
/// 一个源级函数在两侧的落点。
```

### `L18` — `struct Func`

```rust
/// arm64 2.0.60 的源级真名。
```

### `L20` — `struct Func`

```rust
/// arm64 2.0.60 地址。
```

### `L22` — `struct Func`

```rust
/// arm64 字节数。
```

### `L24` — `struct Func`

```rust
/// x86-64 目标的 ELF 虚地址。
```

### `L26` — `struct Func`

```rust
/// x86 字节数。
```

### `L28` — `struct Func`

```rust
/// 判据。
```

### `L32` — const FUNCTIONS: [Func; 3] = [

```rust
/// 本模块 **3 个**源级函数（2.0.60 arm64 权威名单）。
```

### `L60–L62` — const LOCATIONS: [(u32, u32, u32, u32); 3] = [

```rust
/// `src/function_button_manager.rs` 的全部 `panic::Location`：**3 个**。
///
/// 字段：`(line, col, Location 结构体地址, 引用它的函数)`。
```

### `L69–L71` — const DISPATCH: [(&str, u32, u32); 8] = [

```rust
/// 闭包能分发到的 `GraphwarFunctionInput` 方法：`(方法名, arm64 地址, arm64 字节)`。
///
/// 这 8 条就是 `new::{{closure}}` 的**全部**游戏内被调者（穷举）。
```

### `L83–L86` — const CLOSURE_ASSERTS: usize = 3

```rust
/// 闭包里的 `assert_failed::<usize, usize>` 次数：**3**。
///
/// 真值（arm64）：`0x424fa4` / `0x425044` / `0x4250b4`。`new` 里另有 **1** 处（`0x42487c`），
/// 那个不属于闭包。
```

### `L89` — const ONLY_CALLER: u32 = 0x003a_2e10

```rust
/// 唯一直接调用者为 GraphwarRootNode::ready（ELF vaddr）。
```

### `L92` — const FIND_BUTTONS_API: [&str; 4] = [

```rust
/// 两个管理器的子树遍历均调用这些 API。
```

### `L100` — enum ButtonEdit<'a>

```rust
/// 同一套编辑分发用于实际 Gd 与离线记录器，命令文本只在回调期间借用。
```

### `L117` — struct FunctionButtonManager<B, I>

```rust
/// 观测：Rc<RefCell<_>> 分配 88 B。数据区 +0 Vec，+24 回调，+40 输入框 Gd。
```

### `L126–L127` — fn find_buttons(&mut self, root: impl ButtonTree<Button = B>)
- Scope: `impl <B: ButtonHandle, I: FunctionButtonInput> FunctionButtonManager<B, I>`

```rust
/// 0x3f00b0。0x3f0353 在管理器已分配并独占借用时传入载荷首址。
/// 只检查后代，即使命中按钮也会继续遍历它的子节点。
```

### `L137` — fn new(
- Scope: `impl <B: ButtonHandle, I: FunctionButtonInput> FunctionButtonManager<B, I>`

```rust
/// 0x3f0270。先按先序遍历收集，再向每颗按钮追加一个捕获管理器的闭包。
```

### `L158` — fn on_button_pressed(&mut self, command: &str)
- Scope: `impl <B: ButtonHandle, I: FunctionButtonInput> FunctionButtonManager<B, I>`

```rust
/// 0x3f06b0 new::{{closure}}。按原始 UTF-8 字节匹配，上一段按钮带 U+FE0E。
```

### `L190` — fn func(name: &str) -> Option<&'static Func>

```rust
/// 按名字查一条 [`FUNCTIONS`]。
```

### `L195` — fn dispatch_target(method: &str) -> Option<(&'static str, u32, u32)>

```rust
/// 按方法名查 [`DISPATCH`]。
```

### `L200` — fn size_ratio(f: &Func) -> Option<f64>

```rust
/// x86 与 arm64 的字节数比值。
```
