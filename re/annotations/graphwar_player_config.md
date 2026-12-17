# Reverse-Engineering Annotations: `src/graphwar_player_config.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_player_config.rs`)
- **Current location**: `src/graphwar_player_config.rs`
- **Migrated comment lines**: 41 full-line comments (22 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L11`

```rust
//! 原版玩家档案：七个 String、变更计数与两个 bool（Linux 对象大小 0xb0）。
//!
//! `name +0x00`；保存用外观 `+0x18/+0x30/+0x48`；当前显示外观
//! `+0x60/+0x78/+0x90`；计数 `+0xa8`；选择提交开关 `+0xac`；静音 `+0xad`。
//! 原字段名未恢复；`saved_*` / `selection_unlocked` 为按行为命名，字段作用为观测。
//! 此处不是按项维护的“解锁列表”。原版 lock/unlock 不接收外观名。
//!
//! 构造、读盘、OS 名字回退、状态转换与保存字节真值来自 `tools/player_config_oracle.py`，
//! 原版机器码运行时只替换分配器和 Godot FileAccess / OS 接缝，见 `fixtures/player_config_truth.jsonl`。
//! `GraphwarRootNode::init` 读盘后把同一份档案交给后端。读盘前的分平台默认值见
//! `tools/profile_platforms.py`，根节点及后端的引用关系见 `tools/root_init_oracle.py`。
```

## Item & Inline Reverse-Engineering Comments

### `L24` — struct GraphwarPlayerConfig

```rust
/// 字段顺序按 Linux 观测布局排列；String 内部布局仍由 Rust 工具链决定。
```

### `L47–L48` — fn before_load(android: bool) -> Self
- Scope: `impl GraphwarPlayerConfig`

```rust
/// Android 0x391678 写零。Linux、Windows 与 macOS 两种架构在调用 load 之前
/// 写入的两个标志为 1、0。iOS 尚无样本，暂沿用桌面初值。
```

### `L64–L67` — fn new<F: PlayerConfigReadFile + ?Sized, E: PlayerConfigEnv + ?Sized>(
- Scope: `impl GraphwarPlayerConfig`

```rust
/// 原版 `GraphwarPlayerConfig::new`（按平台初始化后立即调用 `load`）。
///
/// 状态与 FileAccess / OS 接缝调用序经 `tools/player_config_oracle.py` 逐位验收，
/// 见 `fixtures/player_config_truth.jsonl`。
```

### `L77–L83` — fn load<F: PlayerConfigReadFile + ?Sized, E: PlayerConfigEnv + ?Sized>(
- Scope: `impl GraphwarPlayerConfig`

```rust
/// 原版 `GraphwarPlayerConfig::load`：以 READ 打开 `user://player.config`，按行以 `:` 拆分
/// 并取前两段 Unicode `trim()` 更新 `name`/当前外观/`muted`；成功打开且 `selection_unlocked`
/// 为真时把当前三项外观复制到 `saved_*`。成功打开的文件都会关闭。若 `name` 仍为空，按
/// `USERNAME` → `USER` → `"player"` 顺序经 OS 环境变量回退（环境变量值不做 trim，也不二次判空）。
/// 不调用 `save()`，也不递增 `change_counter`。
///
/// 行为与接缝调用序经 `tools/player_config_oracle.py` 逐位验收，见 `fixtures/player_config_truth.jsonl`。
```

### `L125–L127` — fn set_name<F: PlayerConfigFile + ?Sized>(
- Scope: `impl GraphwarPlayerConfig`

```rust
/// 原版 `GraphwarPlayerConfig::set_name`（Linux 经 `PlayerShowcase::on_text_change` 内联调用，
/// 行为与写盘字节经 `tools/player_config_oracle.py` 逐位验收；Windows 2.0.60 保留同名独立符号）：
/// 替换 `name`，立即调用 `save`，再回绕递增 `change_counter`；不受 `selection_unlocked` 限制。
```

### `L138–L141` — fn set_muted<F: PlayerConfigFile + ?Sized>(&mut self, muted: bool, file: &mut F)
- Scope: `impl GraphwarPlayerConfig`

```rust
/// 原版 `GraphwarPlayerConfig::set_muted`（Linux 经 `GraphwarRootNode::process_button_pressed`
/// `"toggle_mute"` 分支内联调用，行为与写盘字节经 `tools/player_config_oracle.py` 逐位验收；
/// Windows 2.0.60 保留同名独立符号）：写 `muted`，立即调用 `save`，再回绕递增 `change_counter`；
/// 不受 `selection_unlocked` 限制。
```

### `L148` — fn set_skin<F: PlayerConfigFile + ?Sized>(
- Scope: `impl GraphwarPlayerConfig`

```rust
/// Linux `0x417e20`：允许提交时先保存，再改当前皮肤并递增计数。
```

### `L163` — fn set_face<F: PlayerConfigFile + ?Sized>(
- Scope: `impl GraphwarPlayerConfig`

```rust
/// Linux `0x417d50`：文件打开失败也继续更新当前脸与计数。
```

### `L178` — fn set_hat<F: PlayerConfigFile + ?Sized>(&mut self, hat: impl Into<String>, file: &mut F)
- Scope: `impl GraphwarPlayerConfig`

```rust
/// Linux `0x417c70`：`+0xac` 为真时更新 `+0x48` 并保存，之后才更新 `+0x90`。
```

### `L189–L190` — fn lock(&mut self)
- Scope: `impl GraphwarPlayerConfig`

```rust
/// Linux `0x4173f0`：禁止提交，保存用三项重置为默认；当前显示三项不变。
/// 不写文件；每次调用均递增计数，故不是旧模型中的幂等集合删除。
```

### `L199` — fn unlock(&mut self)
- Scope: `impl GraphwarPlayerConfig`

```rust
/// Linux `0x417ba0`：允许提交，当前三项复制到保存用三项；不写文件。
```

### `L208–L209` — fn save<F: PlayerConfigFile + ?Sized>(&self, file: &mut F)
- Scope: `impl GraphwarPlayerConfig`

```rust
/// Linux `0x417560`：按固定次序写 name、保存用外观和小写布尔，含最后换行。
/// FileAccess 引擎侧及异常展开不在机器码字节验收范围内。
```

### `L229` — `mod tests > fn profile_defaults_before_load_follow_the_target()`

```rust
// tools/profile_platforms.py 执行五个发行库的 new，在第一次 load 取样。
```
