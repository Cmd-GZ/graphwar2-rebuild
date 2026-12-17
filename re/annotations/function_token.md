# Reverse-Engineering Annotations: `src/function_token.rs`

- **Baseline source**: `master @ 670cee9f` (`src/function_token.rs`)
- **Current location**: `src/function_token.rs`
- **Migrated comment lines**: 24 full-line comments (15 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L5`

```rust
//! 原版 `function_token::FunctionToken`（Linux `0x47fd60`，Android `0x3c0da0`）。
//!
//! 该构造函数只看一个片段。完整公式的大小写、π 替换和正则匹配位于
//! [`crate::math_function::MathFunction::new`]。例如这里能直接接受 `"1e-2"` 与 `"ˆ"`，
//! 正则却不会把它们整段传进来。两套入口的真值见 `tools/math_function_oracle.py`。
```

## Item & Inline Reverse-Engineering Comments

### `L7–L9` — enum FunctionToken

```rust
/// Linux 0x47ffb0 / Android 0x3c10fc 的格式化分派逐项给出名称。
/// tag 占 8 字节，只有 CONST 读 +8 的 f64。None 用 tag 20。
/// 原版是否显式声明 repr 未知，这里固定观测到的判别值布局。
```

### `L36–L37` — const TOKEN_PATTERN: &str =

```rust
/// 原版正则，Linux `0x1c4347`、Android `0x19dcb4` 共 77 字节。
/// `y'` 先于 `y`，`exp` 先于 `e`。`5.` 只匹配 `5`，`.5` 则整段匹配。
```

### `L41` — const PI_ALIAS_UNREACHABLE: &str = "pi"

```rust
/// `pi` 在完整公式中先替换成 `n`。直接调用片段构造函数也识别 `pi`。
```

### `L43` — const CARET_ALIAS: char = 'ˆ'

```rust
/// U+02C6，构造函数认得的第二个 ^ 写法，未列入正则。
```

### `L46–L47` — const PRECEDENCE: [u32; 20] = [

```rust
/// Linux 0x1c4838、Android 0x19e18c 和 Windows RVA 0x14ce994 的完整 20 项表。
/// 数值越小，结合越紧。括号的值为 1，转换器在比较前单独处理括号。
```

### `L53` — fn precedes(&self, other: &Self) -> bool
- Scope: `impl FunctionToken`

```rust
/// Windows RVA 0x4a330。0x4a343 的 setb 是无符号严格小于。
```

### `L58–L59` — fn new(text: &str) -> Option<Self>
- Scope: `impl FunctionToken`

```rust
/// `0x4eda69` 经槽 `0x9bac20` 调用。先试浮点数，失败再按字节长度分派。
/// 未识别返回 tag 20（Linux `0x47fd85`），用 `None` 表示。
```

### `L65` — `impl FunctionToken > fn new(text: &str) -> Option<Self>`

```rust
// 1 字节：0x3c0e90 的 82 项字符跳转表（覆盖 '('.=0x79 即 'y'）
```

### `L77` — `impl FunctionToken > fn new(text: &str) -> Option<Self>`

```rust
// 2 字节：0x3c0de8 的四次 16 位比较
```

### `L81` — `impl FunctionToken > fn new(text: &str) -> Option<Self>`

```rust
// 3 字节：0x3c0ee0 的六次 (16 位 + 8 位) 比较
```

### `L88` — `impl FunctionToken > fn new(text: &str) -> Option<Self>`

```rust
// 4 字节：0x3c0e64 的一次 32 位比较
```

### `L95` — fn new(text: &str) -> Option<FunctionToken>

```rust
/// 兼容既有调用者。片段解析统一走原版类型方法。
```

### `L113` — `mod tests > fn numbers_become_const_tokens()`

```rust
// 原版正则允许 ".5"（`[0-9]*` 可以为空）
```

### `L136` — `mod tests > fn brackets_are_tags_18_and_19()`

```rust
// 这两个值决定 polish_notation_converter 的深度计数
```
