# Reverse-Engineering Annotations: `src/plane.rs`

- **Baseline source**: `master @ 670cee9f` (`src/plane.rs`)
- **Current location**: `re/scaffold/plane.rs (legacy scaffold moved out of src/)`
- **Migrated comment lines**: 93 full-line comments (23 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L12`

```rust
//! 坐标系与碰撞掩膜。
//!
//! 两个独立来源的观测，各自有明确出处：
//!
//! - **变换**：**已搬走** —— `px = x*1000/50 + 500`、`py = y*1000/50 + 300` 是从
//!   `0x4be3e0`（`graphwar_plane.rs:174:18`，`GraphwarPlane::obstacle_partial_update_event`）
//!   里逐条读出来的，所以函数体搬到 `src/graphwar_plane.rs`（见那里的 [`to_pixel`] 文档）。
//!   本文件保留 `pub use` 再导出，调用点与既有断言一行未改。
//! - **掩膜**：`0x3f15b0`（`graphwar_obstacle_manager.rs`）里的伪代码，
//!   `idx = py*1000 + px`、`mask[idx] != 0xFF`、越界算命中。
//!
//! 详见 `docs/08-plane.md` §4 与 §6；搬家理由见 `docs/16-client.md` §23。
```

## Item & Inline Reverse-Engineering Comments

### `L14` — const CANVAS_W: u32 = 1000

```rust
/// 画布宽度（像素）。
```

### `L16` — const CANVAS_H: u32 = 600

```rust
/// 画布高度（像素）。
```

### `L19` — const BOARD_W: f64 = 50.0

```rust
/// 棋盘在游戏单位下的宽（`x ∈ [-25, 25]`）。
```

### `L21` — const BOARD_H: f64 = 30.0

```rust
/// 棋盘在游戏单位下的高（`y ∈ [-15, 15]`）。
```

### `L24` — const PX_PER_UNIT: f64 = CANVAS_W as f64 / BOARD_W

```rust
/// 每游戏单位对应的像素数：`1000 / 50`。
```

### `L27` — const EMPTY: u8 = 0xFF

```rust
/// 掩膜里的"空"值。
```

### `L30–L35`

```rust
/// 游戏坐标 -> 像素坐标（**实现在 `src/graphwar_plane.rs`**）。
///
/// 归属证据：这条式子的出处 `0x4be3e0` 是 `GraphwarPlane::obstacle_partial_update_event`
/// （`panic::Location` 锚 `src/graphwar_plane.rs:174:18`，两侧双向唯一），不属掩膜模块。
/// 掩膜那两个函数（`0x3f11e0` / `0x3f15b0`）各自内联了同一个式子，所以这里只是**再导出**，
/// 保证 `_scaffold/` 与 `plane.rs` 既有断言不用改。
```

### `L38` — fn in_canvas(px: i32, py: i32) -> bool

```rust
/// 像素坐标是否落在画布内。
```

### `L43` — fn mask_index(px: i32, py: i32) -> usize

```rust
/// 掩膜下标。调用方必须先确认 [`in_canvas`]。
```

### `L48–L51` — fn is_occupied(mask: &[u8], x: f64, y: f64) -> bool

```rust
/// 单点碰撞测试：与 `0x3f15b0` 同构。
///
/// **越界一律算命中**（原程序直接返回 1），这是有玩法含义的行为，
/// 不是防御性编程：棋盘外等价于阻挡。
```

### `L60` — `fn is_occupied(mask: &[u8], x: f64, y: f64) -> bool`

```rust
// 掩膜长度不足时原程序会 panic（越界检查），这里保守地当作命中
```

### `L65` — fn empty_mask() -> Vec<u8>

```rust
/// 新建一张全空的掩膜。
```

### `L70` — fn raster_params(x: f64, y: f64, size: f64) -> (i32, i32, i32)

```rust
/// 游戏坐标转像素。场景局部刷新、碰撞与光栅化使用相同的截断顺序。
```

### `L76` — fn rasterize(mask: &mut [u8], x: f64, y: f64, size: f64, fill: u8)

```rust
/// 历史调用方的切片接口。唯一的绘制算法归属 `GraphwarObstacleData`。
```

### `L87–L91` — fn fnv1a64(b: &[u8]) -> u64
- Scope: `mod tests`

```rust
/// FNV-1a 64：整张掩膜的指纹。
///
/// 为什么不是 sha256：测试不该为了一条断言引依赖；指纹只用来**与本文件注释里的
/// 真值比对**，真值由 `tools/gen_test_expectations.py` 用同一个 FNV 从真二进制算出来
/// （该脚本同时把 sha256 记进 `fixtures/test_expectation_truth.tsv`，可交叉复核）。
```

### `L101` — fn pixel_center(x: f64, y: f64) -> (i32, i32)
- Scope: `mod tests`

```rust
/// 与 `0x3f11e0` 开头同式的像素圆心（`trunc` 向零截断）。
```

### `L109` — fn region43(mask: &[u8], x: f64, y: f64) -> u64
- Scope: `mod tests`

```rust
/// 以像素圆心为中心的 43×43 邻域（出界不取），逐字节喂给 FNV。
```

### `L124` — fn nonempty(mask: &[u8]) -> usize
- Scope: `mod tests`

```rust
/// 非空（`!= 0xFF`）像素数。
```

### `L129–L136` — fn raster_center_is_filled_and_bounded()
- Scope: `mod tests`

```rust
/// 圆心被硬填充、半径 20 px 之外为空。
///
/// **真值来源（逐位）**：`unicorn` 直调真二进制 `0x3f11e0`
/// （`void f(double x, double y, double size, long mask_ptr, ulong mask_len, byte fill)`）：
/// 整张掩膜 FNV-1a 64 = `02b3fa207a593a42`、非空像素 **1369**。
/// 复算：`.reference/venv/bin/python tools/gen_test_expectations.py`
/// （产物 `fixtures/test_expectation_truth.tsv` 的 `plane/A04` 段，
/// 二进制 `libgraphwarrust.so` sha256 `9a538115…`，见 `docs/06-verification.md` (6-35)）。
```

### `L141` — `mod tests > fn raster_center_is_filled_and_bounded()`

```rust
// 圆心被硬填充
```

### `L143` — `mod tests > fn raster_center_is_filled_and_bounded()`

```rust
// 半径 20px：(500±25, 300) 一定在圆外
```

### `L146` — `mod tests > fn raster_center_is_filled_and_bounded()`

```rust
// ★ 真二进制：整张掩膜与非空计数（改前这里只有上面三个自查点）
```

### `L152–L158` — fn raster_edge_values_match_the_binary()
- Scope: `mod tests`

```rust
/// 抗锯齿环的覆盖率值。
///
/// **真值来源（逐位）**：`unicorn` 直调 `0x3f11e0`。
/// ① `raster(0,0,1.0,0x00)`：圆心 43×43 邻域 FNV = `c59ec7f3ced7568f`（整张 = `02b3fa207a593a42`）；
/// ② `raster(-7.5,3.25,0.6,0x00)`（另一个圆心与半径）：整张 FNV = `0c8cecf0b8679dde`，
///    圆心邻域 = `9b4da9559b9b22af`，非空 517。
/// 复算命令同 [`raster_center_is_filled_and_bounded`]。
```

### `L161` — `mod tests > fn raster_edge_values_match_the_binary()`

```rust
// 以下两个值取自**真二进制**（unicorn 调用 0x3f11e0 的输出）
```

### `L166` — `mod tests > fn raster_edge_values_match_the_binary()`

```rust
// ★ 整块邻域与整张掩膜（改前只有上面两个像素）
```

### `L171` — `mod tests > fn raster_edge_values_match_the_binary()`

```rust
// 第二个形态：不同圆心 + 不同半径（size=0.6 ⇒ r = 12 px）
```

### `L180–L184` — fn raster_is_symmetric()
- Scope: `mod tests`

```rust
/// 掩膜关于竖直轴对称。
///
/// 改前这是**纯对称性自查**（实现整体歪掉也对称 ⇒ 恒真）。
/// **真值来源（逐位）**：真二进制 `0x3f11e0` 的整张掩膜 FNV-1a 64 = `02b3fa207a593a42`；
/// 对称性现在只是它的**推论**，不是证据本身。
```

### `L202–L206` — fn raster_respects_fill_value()
- Scope: `mod tests`

```rust
/// `fill` 是**参数**（可见值不只有 `0x00/0xFF`）。
///
/// **真值来源（逐位）**：`unicorn` 直调 `0x3f11e0` 的 `raster(0,0,1.0,0x10)`：
/// 整张 FNV = `79451d1cbca12e52`、圆心邻域 = `9dda82dcc0dce97f`、非空 1369
/// （与 `fill=0x00` 的非空数相同、但**每个环像素的值不同**）。
```

### `L212` — `mod tests > fn raster_respects_fill_value()`

```rust
// ★ 真二进制：整张 + 邻域（改前只查了圆心一个像素）
```

### `L220–L223` — fn raster_clips_at_canvas_edge()
- Scope: `mod tests`

```rust
/// 圆心贴右下角时不写出画布，且画布内留下的痕迹与真二进制逐字节相同。
///
/// **真值来源（逐位）**：`unicorn` 直调 `0x3f11e0` 的 `raster(24.5,14.0,1.0,0x00)`：
/// 整张 FNV = `632a27f5d728a664`、非空像素 **1053**（全图 600000 ⇒ 绝大多数被裁掉）。
```

### `L227` — `mod tests > fn raster_clips_at_canvas_edge()`

```rust
// 圆心贴右下角，不应 panic，也不应写出画布
```

### `L230` — `mod tests > fn raster_clips_at_canvas_edge()`

```rust
// 角落附近确实被画到了
```

### `L234` — `mod tests > fn raster_clips_at_canvas_edge()`

```rust
// ★ 真二进制：整张掩膜（改前 "touched" 近乎恒真）
```

### `L242` — `mod tests > fn pixel_mapping_truncates_toward_zero()`

```rust
// 实测：游戏坐标 -0.05 -> 像素 499（不是 498），即 -0.05*20+500 = 499.0 截断
```

### `L245` — `mod tests > fn pixel_mapping_truncates_toward_zero()`

```rust
// 掩膜按像素寻址：标记 499 只影响 -0.05，不影响 0.0
```

### `L252–L260` — fn occupied_helper_sees_rasterized_pixels()
- Scope: `mod tests`

```rust
/// 单点碰撞判据在**真掩膜**上的判决。
///
/// **真值来源（逐位）**：`unicorn` 直调真二进制 `0x3f15b0`
/// （`GraphwarObstacleManager::is_obstacle`；`rdi` = manager，`self+0x18` 指向
/// `ArcInner`，锁字 `+0x10`、`{cap,ptr,len}` 在 `+0x18/+0x20/+0x28`，坐标走**指针** `rsi`），
/// 输入掩膜 = `0x3f11e0` 的 `raster(0,0,1.0,0x00)` 真输出。
/// 判决：`(0,0)→1`、`(24,14)→0`、`(-0.05,0)→1`、`(0.05,0)→1`、`(24.99,14.99)→0`。
///
/// 改前这条是"我方掩膜 + 我方判据"互相印证 ⇒ 两边同错也绿；现在两边都是真二进制。
```

### `L267` — `mod tests > fn occupied_helper_sees_rasterized_pixels()`

```rust
// ★ 真二进制 0x3f15b0 在这张真掩膜上的判决
```
