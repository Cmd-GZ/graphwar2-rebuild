# Reverse-Engineering Annotations: `src/math_function/to_text.rs`

- **Baseline source**: `master @ 670cee9f` (`src/math_function/to_text.rs`)
- **Current location**: `src/math_function.rs (merged back into flat module)`
- **Migrated comment lines**: 28 full-line comments (14 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L3`

```rust
//! 原版 `MathFunction::to_string_recursive`，Linux 0x4ec160..0x4ed66e，Android 0x445a38。
//! 两个平台都向首个地址参数写入一个新 String。Ghidra 切出的 0x4eccb3
//! 包含 src/math_function.rs:285:28 的错误分支。见 docs/06 §40。
```

## Item & Inline Reverse-Engineering Comments

### `L8` — const CONST_DECIMALS: usize = 2

```rust
/// 0x4ec9c9 的浮点参数，0x19f3e0 的精度。常数按固定两位小数打印。
```

### `L16` — fn to_string(&self) -> String
- Scope: `impl MathFunction`

```rust
/// Windows RVA 0x2f550。原版固有方法直接返回递归生成的 String。
```

### `L22–L24` — fn to_string_recursive(&self, pos: &mut usize) -> String
- Scope: `impl MathFunction`

```rust
/// 自 0x4ec174 取当前游标，0x4ec195 在分派前自增。
/// 每次调用独立构造一个字符串，0x4ece5b 返回前已释放中间子串。
/// 越过末尾时返回空串。括号在转换前缀时已消去，直接传入会走 0x4ece6d。
```

### `L37` — `impl MathFunction > fn to_string_recursive(&self, pos: &mut usize) -> String`

```rust
// 例如 0x4ec407 的 "(" 与 0x4ec21b 的 "tan("。
```

### `L58` — `impl MathFunction > fn to_string_recursive(&self, pos: &mut usize) -> String`

```rust
// 0x4ec42c、0x4ec46a、0x4ec48b 分别求左、追加减号、求右。
```

### `L86–L98` — fn to_string_recursive_matches_the_real_function()
- Scope: `mod tests`

```rust
/// `MathFunction::to_string_recursive` 的**真值来自 unicon 直调 `0x4ec160`**
/// （本轮的 `gwemu` 复跑，与 `fixtures/to_text.tsv` 同源；`pos` 的回传值也一并比）。
///
/// ```text
/// [(VAR_X)]                        -> "x"        pos_after=1
/// [(ADD, VAR_X, C(3))]             -> "(x+3.00)" pos_after=3
/// [(SIN, VAR_X)]                   -> "sin(x)"   pos_after=2
/// [(NEG, VAR_X)]                   -> "-x"       pos_after=2
/// [(CONST 3.14159)]                -> "3.14"     pos_after=1
/// [(MUL, C(2), VAR_X)]             -> "(2.00*x)" pos_after=3
/// [(ADD, VAR_X)]                   -> "(x+)"     pos_after=2   ← 缺右操作数给空串
/// [(ADD, VAR_X, C(3), C(4))]       -> "(x+3.00)" pos_after=3   ← 多余 token 不吃
/// ```
```

### `L127` — fn to_string_recursive_starts_at_the_given_pos()
- Scope: `mod tests`

```rust
/// 起点不在 0 时也一样（原版第 3 个参数就是 `&mut pos`）。
```

### `L146` — `mod tests > fn leaves_and_functions()`

```rust
// 函数括号 + 二元括号两层都在（真二进制 `sqrt((x+1.00))`，见 docs/119 §3.2）
```

### `L161` — `mod tests > fn binary_ops_are_always_parenthesised()`

```rust
// ^ 的左结合结构原样保留：((x^2.00)^3.00)
```

### `L190` — `mod tests > fn constants_use_two_decimals()`

```rust
// 没有 π / e 特判
```

### `L206` — inline: `assert_eq!(to_text(&toks), "x");`

```rust
// 只消费第一个 token，与二进制一致
```

### `L214` — `mod tests > fn extra_tokens_are_left_unconsumed()`

```rust
// 二进制只消费一棵子树；多出来的 token 不参与输出
```
