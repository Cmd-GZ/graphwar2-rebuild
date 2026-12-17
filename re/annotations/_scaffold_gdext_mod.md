# Reverse-Engineering Annotations: `src/_scaffold/gdext_mod.rs`

- **Baseline source**: `master @ 670cee9f` (`src/_scaffold/gdext_mod.rs`)
- **Current location**: `re/scaffold/gdext_mod.rs (baseline scaffold archive)`
- **Migrated comment lines**: 88 full-line comments (16 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L21`

```rust
//! **不是原版的东西**：用**官方 gdext**（`godot` crate 0.5）重写的 GDExtension 绑定层。
//!
//! 战役、棋盘等控制器由相应的原版模块实现。这里保留扩展入口、
//! GW2Rebuild 诊断接口。AxisDrawer 自检方法见 axis_drawer_diagnostics.rs。
//!
//! # 怎么打开
//!
//! ```text
//! cargo build --release --features gdext-bindings
//! ```
//!
//! 默认**关闭**，`gdext_mod` 整个模块不参与编译。
//! 打开后手写入口 `_scaffold::gdext` 被 `#[cfg(not(feature = "gdext-bindings"))]` 关掉，
//! 因为两份入口都导出符号 `gdext_rust_init`，一个 `.so` 里只能有一个。
//!
//! # 这里**没有**第二份算法
//!
//! `ping` 之外的四个方法全部直接调 [`super::api`] 里的纯 Rust 函数
//! （`calculate_path` / `calculate_path_mode` / `hit_test` / `level_obstacles`），
//! 结果整形复用同一组 `*_pairs()`。本文件只做 **Godot 类型 ↔ Rust 类型** 的搬运，
//! 与手写 FFI 层搬的是同一批数。
```

## Item & Inline Reverse-Engineering Comments

### `L28–L29`

```rust
// T72 归一：本文件原来有一份与 `api.rs` 逐字符相同的 `triples`（台账 C 档）。
// 入参形状检查只该有一处 ⇒ 直接用 `api::triples`。
```

### `L33–L38`

```rust
// ---------------------------------------------------------------------------
// 1. 类型搬运（Rust 域 → Godot 域）
// ---------------------------------------------------------------------------
//
// 手写 FFI 层是自己调 `variant_from_type_constructor` 一个个塞 Variant；
// gdext 这里全交给 `ToGodot`，一行 `dict.set(k, v)` 搞定。
```

### `L40–L45` — fn v2(x: f64, y: f64) -> Vector2

```rust
/// `(f64, f64)` → Godot `Vector2`。
///
/// 注意精度：Godot 的 `Vector2` 是 **f32**（单精度构建），手写层写
/// `PACKED_VECTOR2_ARRAY` 时也是 f32，所以两边**同样**掉一遍精度，没有差别。
/// `hit_test` 的入参 `obstacles` / `soldiers` 故意用 `PackedFloat64Array`
/// 就是为了不在这条路上丢精度（`docs/120`）。
```

### `L51` — fn set_value(dict: &mut VarDictionary, key: &str, value: &ApiValue)

```rust
/// [`ApiValue`] 落进 `Dictionary`。键的**顺序**由调用方的 `*_pairs()` 决定，这里不改。
```

### `L78` — fn dict_of(pairs: &[(&'static str, ApiValue)]) -> VarDictionary

```rust
/// 把 `*_pairs()` 的产物整形成 GDScript 看到的 `Dictionary`。
```

### `L88–L90`

```rust
// 注意：`dict_of()` / `set_value()` **没法写普通单测** —— `VarDictionary::new()`
// 要调引擎的构造函数，没有 Godot 进程就会 panic。所以这层只在真实引擎里验：
// `client/tools/gdext_check.gd` 的 24 条断言把每个键都读了一遍。
```

### `L92–L94`

```rust
// ---------------------------------------------------------------------------
// 2. `GW2Rebuild`：算法出口单例（父类 `RefCounted`，与手写层同一个类名）
// ---------------------------------------------------------------------------
```

### `L96–L111` — struct GW2Rebuild

```rust
/// GDScript 侧的算法出口。**类名与方法名与手写注册逐字一致**：
///
/// ```text
/// GW2Rebuild.ping() -> String
/// GW2Rebuild.path_calculate(expr: String, x0: float, y0: float, direction: float) -> Dictionary
/// GW2Rebuild.path_calculate_mode(expr: String, x0: float, y0: float, direction: float,
///                                mode: String) -> Dictionary
/// GW2Rebuild.hit_test(points: PackedVector2Array,
///                     obstacles: PackedFloat64Array,
///                     soldiers: PackedFloat64Array) -> Dictionary
/// GW2Rebuild.level_obstacles(level_index: int, seed: int) -> Dictionary
/// ```
///
/// `ping` 的返回值与手写层**不同**：手写层 `ping` 是空方法（`has_return_value = 0`），
/// 这里返回 `"pong:gdext"`。理由是可验证性——headless 里打印一次就能分辨
/// "加载的是 gdext 版还是手写版"，而客户端没有任何地方读 `ping` 的返回值。
```

### `L130` — fn ping(&self) -> GString
- Scope: `impl GW2Rebuild`

```rust
/// 存活探针。返回 `"pong:gdext"`（见类型文档里"为什么与手写层不同"）。
```

### `L136` — fn path_calculate(&self, expr: GString, x0: f64, y0: f64, direction: f64) -> VarDictionary
- Scope: `impl GW2Rebuild`

```rust
/// `y = f(x)` 弹道采样（`docs/116`）。
```

### `L143` — fn path_calculate_mode(
- Scope: `impl GW2Rebuild`

```rust
/// 带模式的弹道采样（`docs/138`）：`mode` 取 `"normal"` / `"ode"`（大小写不敏感）。
```

### `L157` — fn hit_test(
- Scope: `impl GW2Rebuild`

```rust
/// 命中判定（`docs/120`）。入参一律**棋盘坐标**，像素换算在内核里做一次。
```

### `L170–L171` — `impl GW2Rebuild > fn hit_test(`

```rust
// 步长 3 的约定由调用方保证；长度对不上时给 bad_obstacles / bad_soldiers，
// 与手写层**同一套错误码**（那边也是先 `triples()` 再调同一个函数）。
```

### `L180` — fn level_obstacles(&self, level_index: i64, seed: i64) -> VarDictionary
- Scope: `impl GW2Rebuild`

```rust
/// 关卡 → 障碍（`docs/126`）：`[x, y, size] * n`，与 `hit_test` 第 2 个入参同一种数组。
```

### `L187` — fn binding_version(&self) -> GString
- Scope: `impl GW2Rebuild`

```rust
/// 这个方法**不在**契约里，只是给自检脚本一个"我是谁"的口子，免得去猜。
```

### `L194` — const BINDING_TAG: &str = "gdext"

```rust
/// 绑定层自己的标签（`ping` 用它区分 gdext 版与手写版）。
```

### `L197–L200` — fn bad_hit(code: &'static str) -> api::HitOutcome

```rust
/// `hit_test` 的入参形状不对时的返回值。
///
/// 手写层是在 `unsafe extern "C"` 回调里直接建这个结构；gdext 版没有那块内存，
/// 所以按 `HitOutcome` 的**公开字段**照抄一份（字段全 `pub`，`api.rs` 不需要改动）。
```

### `L213–L218` — struct Gw2RebuildExtension

```rust
// ---------------------------------------------------------------------------
// 3. 入口
// ---------------------------------------------------------------------------
//
// 只写这几行就够 —— `gdext_rust_init` / 类注册 / 虚方法表 / 属性 / 方法的样板
// 全是宏生成的。手写层为了同样这点东西写了 576 行 ABI 搬运。
```

### `L225` — `impl ExtensionLibrary for Gw2RebuildExtension > fn on_stage_init(stage: InitStage)`

```rust
// Linux 0x420f3e / 0x420f75。gdext 在 Scene 首次加载时也会补调 Core。
```

### `L242–L244` — mod tests

```rust
// ---------------------------------------------------------------------------
// 4. 单测（**不碰引擎**：只测纯逻辑与契约键名）
// ---------------------------------------------------------------------------
```

### `L253` — fn clamp_mode_matches_handwritten_rule()
- Scope: `mod tests`

```rust
/// 判别值收窄：与 `axis_drawer_class.rs` 的同名规则一致（负数→0，>255→255）。
```

### `L263` — fn enumerated_line_count_matches_formula()
- Scope: `mod tests`

```rust
/// 枚举法与公式法在 0/1/2/3 与越界值上一致（`docs/16` §18 的 0/2/20/102）。
```

### `L276` — fn dictionary_keys_reuse_the_api_contract()
- Scope: `mod tests`

```rust
/// 契约键名与 `api.rs` 里那几张表**同一份**（gdext 版不许自己再造一套）。
```

### `L282` — `mod tests > fn dictionary_keys_reuse_the_api_contract()`

```rust
// 键名唯一且非空：`dict_of()` 按顺序塞，重名会静默覆盖。
```

### `L291` — fn gdext_path_uses_the_shared_kernel()
- Scope: `mod tests`

```rust
/// 内核入口还是那一个：gdext 版 `path_calculate` 与手写版调**同一个** `api::calculate_path`。
```

### `L298` — `mod tests > fn gdext_path_uses_the_shared_kernel()`

```rust
// `result_pairs` 的四个键与 `dict_of` 塞进去的顺序一致。
```
