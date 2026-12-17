# Reverse-Engineering Annotations: `src/function_drawer.rs`

- **Baseline source**: `master @ 670cee9f` (`src/function_drawer.rs`)
- **Current location**: `src/function_drawer.rs`
- **Migrated comment lines**: 239 full-line comments (102 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L78`

```rust
//! `function_drawer.rs` —— **把函数曲线画上屏幕的那个模块**（原版 `FunctionDrawer`）。
//!
//! # 它是什么
//!
//! 原版棋盘在 `+0x80` 持有一个绘制器，按士兵 ID 维护 `Line2D`。
//! `update_function` 逐段追加曲线，`draw` 从末端取最多五个位置画圆。
//! 实机取样与两版函数定位见 `docs/16-client.md` §69、§90。
//!
//! # 名字与地址（arm64 2.0.60 未 strip；arm64 地址只用于定名，绝不当 x86 用）
//!
//! ```text
//! readelf -sW .reference/steam/android-2.0.60/libgraphwarrust.so \
//!   | grep -c 'FUNC.*graphwarrust.*function_drawer'
//! ```
//!
//! `graphwarrust::function_drawer::FunctionDrawer` 下有 **5 个**源级方法符号
//! （外加 2 份 `drop_in_place<FunctionDrawer>`，各 104 B）。**没有** `clear_functions` /
//! `set_z_index` —— 见 [`LEGACY_2024_ONLY`]。
//!
//! | 方法 | arm64 2.0.60 | 字节 | x86 vaddr | 字节 | 怎么配上的 |
//! |---|---|---|---|---|---|
//! | `remove_function` | `0x390a2c` | 276 | **`0x498b70`** | 256 | 被调者多重集（`queue_free` + `HashMap::remove_entry`），比值 0.93 |
//! | `update_function` | `0x390b40` | 848 | **`0x498c70`** | 992 | `panic::Location` 唯一锚 + 6 个被调者逐个相同，比值 1.17 |
//! | `update_transform` | `0x390e90` | 528 | **`0x499050`** | 608 | 被调者：`set_width`×2 / `set_scale`×2 / `set_joint_mode`×2，比值 1.15 |
//! | `update_function_fade` | `0x3910a0` | 276 | **`0x4992b0`** | 272 | 被调者：`set_default_color`×1，比值 0.99 |
//! | `draw` | `0x3911b4` | 560 | **`0x4993c0`** | 896 | x86 展开五次读点和画圆，arm64 使用循环 |
//!
//! 字节数比值只作筛选。前四个方法均在 0.61–1.19 内，`draw` 为 1.60。
//! 只有 `0x498c70` 有本模块的 `panic::Location`。其余地址来自调用关系和参数观测。
//!
//! # `update_function` 全解（`0x498c70`，**逐位**）
//!
//! 入参（`objdump` 逐条读，`0x498c70–0x499050`）：
//!
//! ```text
//! rdi = &self          esi = player_id: i32
//! rdx = points ptr      rcx = points.len
//! r8  = new_len        r9d = color（0x00BBGGRR，建节点时用一次）
//! ```
//!
//! 流程：
//!
//! 1. `0x498caa` 用 `self+0x20` 的哈希种子在 `self+0` 的表中按士兵 ID 查找
//!    SIMD 组扫描，Ghidra 的反编译里那段 `pcmpeqb/pmovmskb/tzcnt` 就是它）；
//! 2. 命中且 `new_len <= 已写入数` ⇒ **直接 return，一个点都不加**（`0x498d5a` 的 `ja`）；
//! 3. `0x498f44` 才是追加路径：
//!    * `cmp rsi, rdx` / `ja 0x498fd1` —— `new_len > points.len()` 就走
//!      **切片越界 panic**，Location 就是 `src/function_drawer.rs:45:38`（槽 `0x95a270`）；
//!    * `0x498f51`：`new_len << 4` / `0x498f60`：`written << 4` —— **步长 16 字节 = 一个点**；
//!    * `0x498f90`：`movsd xmm0,[r15]`、`0x498f95`：`movsd xmm1,[r15+8]`
//!      ⇒ 每个点是 **两个 f64**（`x` 在 `+0`、`y` 在 `+8`），再 `cvtsd2ss` 成 `f32`；
//!    * `0x498f8b`：`call 0x407840(&gd, "upcast_ref", 10)`（字面量 `0x1c21a7`，长 10）；
//!    * `0x498fa6`：`esi = 0xffffffff`；`0x498fab`：`call [0x9bbf98]` = **`Line2D::add_point`**，
//!      即 `add_point(Vector2{x,y}, -1)` —— **index = -1 = 追加到末尾**；
//! 4. 循环上界 = `&points[written..new_len]`（左闭右开），**每次调用只补新增的那段**；
//! 5. `0x498fbb` 把新长度写到桶的 `+0x28` 处。
//!
//! ⇒ **是增量追加，不是整条重画**：一条曲线的第 n 帧只 `add_point` 出第 n 帧新增的
//! `new_len - written` 个点；点数变少（`new_len <= written`）时**什么都不做**
//! （曲线不会因为函数变短而缩短 —— 想让它变短得靠 `remove_function` 重建）。
//!
//! 首次见到某个 `player_id` 时（`0x498d68` 起）走"建节点"分支：`Line2D` 由
//! `construct_engine_object` 造出（arm64 同名分支在 `0x390cc0`），随后
//! `set_default_color`（`0x9bbf90`）、`set_z_index`（`0x9bb028`）、
//! `add_child_full`（`0x390d38` 那一族），然后插进 `HashMap`。
//! `color` 只在这里用一次：`r9d` 的 `&0xff` / `>>8` / `>>0x10` 三个字节 ÷ 255.0 → `Color(r,g,b,1)`。
//!
//! # `draw` 的五个采样点
//!
//! Linux `GraphwarPlane::draw` 在 `0x4b6bd8` 调 `0x4993c0`。FDE 到 `0x499736`，
//! 下一入口 `0x499740`。`0x499479` 读 `Line2D::get_point_count`，随后最多五对
//! `get_point_position` 和 `draw_circle`，共同的 `0x1c21a7` 字符串切片是 `upcast_ref`。
//! `tools/function_drawer_oracle.py` 运行原版五个方法并记录实际读点下标和图元。
//!
//! # 地址约定
//!
//! * [`FUNCTIONS`] 里的 `x86` 是 **ELF 虚地址**（`objdump` 口径）；Ghidra/REA 地址 = 本值 + `0x100000`。
//! * `arm64` 只用于定名，**不要**拿它当 x86 地址。
```

### `L634–L636`

```rust
//! 函数表作为 Rust 字段存于 GraphwarPlane 内。Line2D 归属棋盘。
//! 圆形的半径与采样顺序见 tools/function_drawer_oracle.py，
//! 父节点、层序和零长度建线见 tools/plane_init_oracle.py。
```

## Item & Inline Reverse-Engineering Comments

### `L80` — struct Func

```rust
/// 一个源级方法在两侧的落点。`x86 = None` 表示 x86 侧没有可归属的独立函数。
```

### `L83` — `struct Func`

```rust
/// arm64 2.0.60 的源级方法名（未 strip 符号表里的真名）。
```

### `L85` — `struct Func`

```rust
/// arm64 2.0.60 的地址。
```

### `L87` — `struct Func`

```rust
/// arm64 的字节数（`.symtab` 的 `st_size`）。
```

### `L89` — `struct Func`

```rust
/// x86-64 目标（2026-08-28）的 ELF 虚地址。
```

### `L91` — `struct Func`

```rust
/// x86 的字节数（到下一个函数入口的距离，含尾部对齐填充）。
```

### `L93` — `struct Func`

```rust
/// 怎么配上来的（一句话，便于复核）。
```

### `L97–L99` — const FUNCTIONS: [Func; 5] = [

```rust
/// 2.0.60（arm64）里真实存在的 5 个方法 —— **本模块权威名单**。
///
/// 真值来源：`.reference/steam/android-2.0.60/libgraphwarrust.so` 的 `.symtab`。
```

### `L143–L154` — const LEGACY_2024_ONLY: [&str; 2] = ["clear_functions", "set_z_index"]

```rust
/// **两版符号不一致的地方**：2024-07-30（x86，未 strip）的符号表里有这两个方法名，
/// 2.0.60（arm64，同版本）**没有**。
///
/// 按仓库口径（`docs/02` §18 补注）：**以 Android 2.0.60 为准**，即 2.0.60 的
/// `FunctionDrawer` 只有 [`FUNCTIONS`] 那 5 个方法；这两个要么被内联、
/// 要么被删掉了。
///
/// * `set_z_index`：`CanvasItem::set_z_index` 的调用**确实还在** ——
///   在 `update_function` 的"建节点"分支里（arm64 `0x390d04`），
///   所以最可能是**被内联进了 `update_function`**（**推断**）。
/// * `clear_functions` 的批量清场行为见 Linux 棋盘 `0x4bdfe0..0x4be055`，
///   独立方法在 2.0.60 源码中是否仍存在为未知。
```

### `L157–L161` — const LOCATIONS: [(u32, u32, u32, u32); 1] =

```rust
/// `src/function_drawer.rs` 在目标 `.so` 里的**全部** `panic::Location`：**1 个**。
///
/// 字段：`(line, col, Location 结构体地址, 引用它的函数)`。
/// 结构体地址在 `.data.rel.ro`，`refs` 是**引用指令地址**（这里是 `0x498fd1` 那条
/// 越界分支的 `lea`）。
```

### `L165–L166` — const POINT_STRIDE: usize = 16

```rust
/// 点的内存布局（**逐位**，`0x498f51`/`0x498f90`）：步长 16 字节，`x` 在 `+0`、`y` 在 `+8`，
/// **都是 f64**，进 `add_point` 前 `cvtsd2ss` 成 f32。
```

### `L168` — const POINT_X_OFFSET: usize = 0

```rust
/// `x` 在点里的偏移（f64）。
```

### `L170` — const POINT_Y_OFFSET: usize = 8

```rust
/// `y` 在点里的偏移（f64）。
```

### `L173–L174` — const ADD_POINT_INDEX: i32 = -1

```rust
/// 调 `Line2D::add_point` 时传的 index = `0xffffffff`（`esi`，`0x498fa6`）—— Godot 里
/// `add_point(position, index = -1)` 的"追加到末尾"。
```

### `L177–L178` — const ADD_POINT_SLOT: u32 = 0x009b_bf98

```rust
/// 全二进制只有一个 `Line2D::add_point` 的 GOT 槽 `0x9bbf98`，调用点 **1 个**：
/// `0x498fab`（在 `update_function` 的追加循环里）。
```

### `L180` — const ADD_POINT_CALL_SITE: u32 = 0x0049_8fab

```rust
/// 唯一的 `add_point` 调用点。
```

### `L183–L197` — fn append_window(written: usize, new_len: usize) -> Option<std::ops::Range<usize>>

```rust
/// 追加窗口：给定"已写入数"和"本次应有长度"，返回**本次要补的点下标区间**。
///
/// 这就是 `update_function` 的第 2/4 步（`0x498d5a` 的 `ja` + `&points[written..new_len]`）：
/// `new_len <= written` ⇒ `None`（一个点都不加），否则 `written..new_len`。
///
/// ```text
/// fn update_function(&self, id: i32, points: &[(f64, f64)], new_len: usize, color: u32) {
///     let Some(entry) = self.lines.get(&id) else { /* 建 Line2D，color 只在这里用 */ };
///     if new_len <= entry.written { return; }          // 0x498d5a
///     for p in &points[entry.written..new_len] {       // 45:38 的越界 panic 在这儿
///         entry.line.add_point(Vector2::new(p.0 as f32, p.1 as f32), -1);
///     }
///     entry.written = new_len;
/// }
/// ```
```

### `L206–L210` — struct CurveStore

```rust
/// 按 `update_function` 的真实逻辑维护"每个 player id 已写入多少点"的模型。
///
/// 原版是一个 `HashMap<i32, (Gd<Line2D>, usize)>`（hashbrown，`self+0x20`）；
/// 这里用 `BTreeMap` 只是为了**确定性**（每条 key 的判定与原版无关顺序）。
/// 本模型**只**复刻"补哪些点"，不碰任何 Godot 类型。
```

### `L217` — fn new() -> Self
- Scope: `impl CurveStore`

```rust
/// 空表。
```

### `L222–L224` — fn points_to_append(&self, player_id: i32, new_len: usize) -> usize
- Scope: `impl CurveStore`

```rust
/// 一次 `update_function` 调用会 **`add_point` 几个点**。
///
/// 首次出现某个 id 时原版会把 `written` 当 0（新建的 `Line2D` 没有点）。
```

### `L230–L231` — fn commit(&mut self, player_id: i32, new_len: usize) -> Option<std::ops::Range<usize>>
- Scope: `impl CurveStore`

```rust
/// 提交一次 `update_function`：只有真的追加了才推进 `written`（原版两条路径都写回，
/// 但只有在追加分支里才会写 —— 提前 return 的那条不写）。
```

### `L239` — fn written(&self, player_id: i32) -> Option<usize>
- Scope: `impl CurveStore`

```rust
/// 当前的"已写入数"。
```

### `L244` — fn len(&self) -> usize
- Scope: `impl CurveStore`

```rust
/// 有多少条曲线（= 多少个 `Line2D` 子节点）。
```

### `L249` — fn is_empty(&self) -> bool
- Scope: `impl CurveStore`

```rust
/// 一条都没有。
```

### `L255` — fn func(name: &str) -> Option<&'static Func>

```rust
/// 按 [`FUNCTIONS`] 的名字查一条。
```

### `L260` — fn anchored_in_x86() -> usize

```rust
/// 有 x86 地址的源级方法数。只有 `update_function` 带 Location，见 [`LOCATIONS`]。
```

### `L265` — fn size_ratio(f: &Func) -> Option<f64>

```rust
/// x86 与 arm64 的字节数比值，用于"同源"闸（`0.61–1.19`）。
```

### `L270–L272`

```rust
// ---------------------------------------------------------------------------
// 活体纯 Rust 内核与彗星头绘制（Wave 4 Slice 2）
// ---------------------------------------------------------------------------
```

### `L274` — const LINE_WIDTH: f32 = 0.125

```rust
/// `Line2D::set_width` 实参（三平台一致）。
```

### `L277` — const LINE_JOINT_MODE_ROUND: i32 = 2

```rust
/// `Line2D::set_joint_mode` 实参：`2` = `LineJointMode::ROUND`。
```

### `L280` — const DEFAULT_Z_INDEX: i32 = 1

```rust
/// `FunctionDrawer` 构造时的默认 `z_index`（随后由 `GraphwarPlane::init` 设为 `plane_z + 1`）。
```

### `L283` — const REVEAL_POINTS_PER_TICK: f64 = 30.0

```rust
/// `GraphwarPlane::draw` 揭示函数点时的速率（每 tick 30 点）。
```

### `L286` — const MISSING_OWNER_COLOR_PACKED: u32 = 255

```rust
/// Linux 0x4b68d3 和 0x4b699c，两条缺失分支均返回红色（R 为低字节）。
```

### `L289` — fn function_color(

```rust
/// 0x4b6842..0x4b69d1。先按士兵查玩家，再按玩家查颜色。
```

### `L302` — const COMET_CIRCLE_COUNT: usize = 5

```rust
/// `FunctionDrawer::draw` 在每条曲线末端绘制的彗星头圆数量（5 个）。
```

### `L305` — const COMET_CIRCLE_STEP: usize = 5

```rust
/// 相邻两个彗星头圆在点列中的回退步长（5 个点）。
```

### `L308` — const COMET_CIRCLE_RADII: [f32; COMET_CIRCLE_COUNT] = [0.13, 0.12, 0.11, 0.10, 0.09]

```rust
/// 5 个彗星头圆从最前端向后的精确半径表（三平台一致）。
```

### `L311` — const COMET_FILLED: bool = true

```rust
/// `FunctionDrawer::draw` 传给 `draw_circle` 的 `filled` 参数。
```

### `L314` — const COMET_WIDTH: f32 = -1.0

```rust
/// `FunctionDrawer::draw` 传给 `draw_circle` 的 `width` 参数。
```

### `L317` — const COMET_ANTIALIASED: bool = false

```rust
/// `FunctionDrawer::draw` 传给 `draw_circle` 的 `antialiased` 参数。
```

### `L320` — fn unpack_rgb_color(packed: u32) -> [f32; 4]

```rust
/// 解包低 24 位 RGB 颜色（低字节 R、次字节 G、高字节 B，alpha 恒 1.0）。
```

### `L331` — fn revealed_point_count(

```rust
/// 根据小数 tick 与起飞 tick 计算本帧应当揭示的点数：`min(total, trunc((ftick - active_tick) * 30))`。
```

### `L347` — struct CometCircle

```rust
/// `FunctionDrawer::draw` 为单条曲线末端生成的单个彗星头圆原语。
```

### `L355` — fn comet_head_samples(count: usize) -> impl Iterator<Item = (usize, f32)>

```rust
/// Linux 0x499486..0x49971c。每一档先减去偏移，出现负下标即停止。
```

### `L363` — fn comet_head_circles(points: &[(f32, f32)], color: [f32; 4]) -> Vec<CometCircle>

```rust
/// 直接使用曲线当前的 RGBA，包含 `update_function_fade` 写入的透明度。
```

### `L370` — trait FunctionDrawerHost

```rust
/// `FunctionDrawerCore` 面向引擎（或测试记录器）的宿主接缝。
```

### `L372` — fn create_line(&mut self, color: [f32; 4], z_index: i32) -> u64
- Scope: `trait FunctionDrawerHost`

```rust
/// 构造一条 `Line2D`、设好默认颜色与 `z_index` 并挂入父平面，返回句柄。
```

### `L374` — fn add_line_point(&mut self, line_handle: u64, pos: (f32, f32), index: i32)
- Scope: `trait FunctionDrawerHost`

```rust
/// 向指定 `Line2D` 追加点（`index` 恒传 [`ADD_POINT_INDEX`] = `-1`）。
```

### `L376` — fn set_line_default_color(&mut self, line_handle: u64, color: [f32; 4])
- Scope: `trait FunctionDrawerHost`

```rust
/// 更新 `Line2D` 默认颜色（供 `update_function_fade` 改写透明度）。
```

### `L378` — fn set_line_z_index(&mut self, line_handle: u64, z_index: i32)
- Scope: `trait FunctionDrawerHost`

```rust
/// 更新 `Line2D` 的 `z_index`。
```

### `L380` — fn set_line_transform(
- Scope: `trait FunctionDrawerHost`

```rust
/// 更新 `Line2D` 的位置、线宽、缩放与接点样式。
```

### `L389` — fn queue_free_line(&mut self, line_handle: u64)
- Scope: `trait FunctionDrawerHost`

```rust
/// 销毁 `Line2D` 子节点（`queue_free`）。
```

### `L391` — fn draw_circle(
- Scope: `trait FunctionDrawerHost`

```rust
/// 在父平面画布上绘制彗星头圆（`CanvasItem::draw_circle`）。
```

### `L411–L414` — struct FunctionDrawerCore

```rust
/// 原版 `FunctionDrawer` 的活体纯 Rust 内核（普通字段结构体，非 `GodotClass`）。
///
/// 管理每名士兵的 `Line2D` 句柄、当前颜色（含淡出透明度）与已写入点数，
/// 并直接对接活体 `GraphwarFunctionManager` / `SoldierTable` / `GraphwarColorManager`。
```

### `L428` — fn new() -> Self
- Scope: `impl FunctionDrawerCore`

```rust
/// 构造空的 `FunctionDrawerCore`（默认 `z_index = 1`）。
```

### `L436` — fn z_index(&self) -> i32
- Scope: `impl FunctionDrawerCore`

```rust
/// 当前保存的 `z_index`。
```

### `L441` — fn set_z_index(&mut self, z_index: i32, host: &mut dyn FunctionDrawerHost)
- Scope: `impl FunctionDrawerCore`

```rust
/// 设置 `z_index` 并同步更新所有已建 `Line2D` 子节点。
```

### `L449` — fn get_all_functions(&self) -> Vec<u32>
- Scope: `impl FunctionDrawerCore`

```rust
/// 当前正在绘制的全部士兵/函数 ID（有序）。
```

### `L456` — fn line_count(&self) -> usize
- Scope: `impl FunctionDrawerCore`

```rust
/// 当前维护的 `Line2D` 数量。
```

### `L461` — fn written_points(&self, entity_id: u32) -> Option<usize>
- Scope: `impl FunctionDrawerCore`

```rust
/// 某条曲线已写入的点数。
```

### `L466` — fn color_of(&self, entity_id: u32) -> Option<[f32; 4]>
- Scope: `impl FunctionDrawerCore`

```rust
/// 某条曲线当前保存的 RGBA 颜色（含最新淡出透明度）。
```

### `L471–L473` — fn update_function(
- Scope: `impl FunctionDrawerCore`

```rust
/// 增量追加函数曲线点：仅补 `points[written..new_len]`，不变短、不重画。
///
/// 若 `new_len > points.len()`，按原版切片越界语义触发 panic。
```

### `L511` — fn update_function_fade(
- Scope: `impl FunctionDrawerCore`

```rust
/// 更新指定曲线的透明度，同时写回内部颜色缓存（供 `draw` 彗星头继承）与 `Line2D`。
```

### `L526` — fn remove_function(
- Scope: `impl FunctionDrawerCore`

```rust
/// 移除并 `queue_free` 单条曲线。
```

### `L539` — fn clear_functions(&mut self, host: &mut dyn FunctionDrawerHost) -> usize
- Scope: `impl FunctionDrawerCore`

```rust
/// 清空并 `queue_free` 全部曲线（供 `GraphwarPlane::clear_state` 与断线分支调用）。
```

### `L549` — fn update_transform(
- Scope: `impl FunctionDrawerCore`

```rust
/// 对所有曲线应用棋盘变换：居中 `(cx, cy)`、线宽 `0.125`、缩放 `(±scale, -scale)`、圆角接点 `2`。
```

### `L572` — fn draw(&self, host: &mut dyn FunctionDrawerHost) -> usize
- Scope: `impl FunctionDrawerCore`

```rust
/// 执行原版 `FunctionDrawer::draw`：在每条曲线末端绘制最多 5 个递减半径的彗星头圆。
```

### `L591` — fn sync_from_function_manager(
- Scope: `impl FunctionDrawerCore`

```rust
/// 按原版 `GraphwarPlane::draw` 的活体容器读取逻辑，从管理器同步活跃曲线、点揭示与淡出。
```

### `L629–L631` — mod live

```rust
// ===========================================================================
// Godot 绑定与单节点探针
// ===========================================================================
```

### `L646–L648` — const LINE_JOINT_MODE: LineJointMode = LineJointMode::ROUND
- Scope: `mod live`

```rust
/// `Line2D::set_joint_mode` 的实参：**2** = `LINE_JOINT_ROUND`。
///
/// 观测：`0x499158` / `0x49925a` 的 `mov esi, 0x2`，紧跟着就是槽 `0x9bbfa8`（`set_joint_mode`）。
```

### `L651–L662` — struct Curve
- Scope: `mod live`

```rust
/// 一条曲线在表里的 value。原版是 **40 B** 的三元组，顺序就是这三个字段：
///
/// ```text
/// 0x498f17  mov [bucket+0x08], r11      ; Gd<Line2D> 的指针
/// 0x498f1c  mov [bucket+0x10], r10      ; Gd<Line2D> 的 instance id
/// 0x498f21  movdqa xmm0, [rsp+0x30]     ; 建节点时算出来的 Color
/// 0x498f27  movdqu [bucket+0x18], xmm0  ; Color（16 B，alpha 在 +0x24）
/// 0x498f2d  mov [bucket+0x28], 0x0      ; usize 已写入数
/// ```
///
/// `Color` 缓存与增量游标并存，改透明度时写回同一条线
/// （`0x499391` 读回来、`0x499377` 改 alpha、`0x4993a3` 写回 `Line2D`）。
```

### `L664` — `mod live > struct Curve`

```rust
/// 那条 `Line2D` 子节点（原版 value 的 +0x00/+0x08）。
```

### `L666` — `mod live > struct Curve`

```rust
/// 建节点时用的颜色（原版 value 的 +0x10；`update_function_fade` 改它）。
```

### `L668` — `mod live > struct Curve`

```rust
/// 已经 `add_point` 进去几个点（原版 value 的 +0x20）。
```

### `L672–L674` — struct FunctionDrawer
- Scope: `mod live`

```rust
/// GraphwarPlane 内的绘制状态。Linux 0x4b7380、Android 0x4bd73c 返回的棋盘
/// 在 +0x80 放表、+0xb0 放棋盘句柄、+0xc0 放曲线层序。两个版本的空表
/// 均可直接传给 update_function。见 tools/plane_init_oracle.py。
```

### `L681–L683` — fn color_from_packed(packed: i64) -> Color
- Scope: `mod live`

```rust
/// 原版的 `& 0xff` / `>> 8` / `>> 0x10` 三个字节 ÷ 255.0 → `Color(r, g, b, 1)`（`0x498d74`–`0x498da1`）。
///
/// 入参是 GDScript 的 `int`（i64）：**只取低 24 位**，与 `r9d`（低 32 位寄存器）一致。
```

### `L701–L702` — fn update_function(
- Scope: `mod live > impl FunctionDrawer`

```rust
/// Linux 0x498c70。第一次访问就向棋盘添加 Line2D，零个可见点也建线。
/// 在 f64 点列上切片，只有新增坐标会窄化为 Vector2。
```

### `L729` — fn remove_function(&mut self, id: i32) -> bool
- Scope: `mod live > impl FunctionDrawer`

```rust
/// Linux 0x498b70。先从表中删除，节点在帧末释放。
```

### `L739` — fn update_transform(&mut self, x: f32, y: f32, scale: f32, flip: bool) -> i64
- Scope: `mod live > impl FunctionDrawer`

```rust
/// Linux 0x499050。棋盘每次调用一次，已有线条逐条写属性。
```

### `L752` — fn update_function_fade(&mut self, id: i32, alpha: f64) -> Option<f64>
- Scope: `mod live > impl FunctionDrawer`

```rust
/// Linux 0x4992b0。彗星头和线条使用同一份颜色。
```

### `L760` — fn draw(&self, plane: &mut Control)
- Scope: `mod live > impl FunctionDrawer`

```rust
/// Linux 0x4b6bd8 → 0x4993c0。在棋盘的 draw 回调中沿用其 CanvasItem 变换。
```

### `L775` — fn clear_functions(&mut self)
- Scope: `mod live > impl FunctionDrawer`

```rust
/// Linux 0x4bdfaa..0x4be000。在 GraphwarPlane::clear_state 内联执行。
```

### `L805` — fn append_window_is_the_only_increment_rule()
- Scope: `mod live > mod tests`

```rust
/// 增量追加的判定就是 `append_window`：10 → 12 只补 2 个，12 → 5 一个都不补。
```

### `L820` — fn add_point_index_comes_from_the_pure_module()
- Scope: `mod live > mod tests`

```rust
/// `add_point` 的 index 取自纯逻辑（原版 `esi = 0xffffffff`），不是 gdext 的默认值。
```

### `L827` — fn packed_color_low_byte_is_red()
- Scope: `mod live > mod tests`

```rust
/// 打包色 -> `Color`：**低字节是 R**（`0x498d74`–`0x498da1`），alpha 恒 1。
```

### `L835–L836` — `mod live > mod tests > fn packed_color_low_byte_is_red()`

```rust
// 低字节=R ⇒ `0x0000ff` 才是纯红，`0xff0000` 是纯蓝
// （写成 `0xRRGGBB` 的直觉会反过来；headless 脚本里那条断言是同口径）。
```

### `L843` — `mod live > mod tests > fn packed_color_low_byte_is_red()`

```rust
// 只取低 24 位：高位（含 i64 的符号扩展）不进颜色。
```

### `L850` — fn line_width_is_the_bit_pattern_from_rodata()
- Scope: `mod live > mod tests`

```rust
/// 宽度常量是 `.rodata 0x1baff8` 那 4 个字节：`00 00 00 3e` = `0x3e000000` = 0.125。
```

### `L855` — `mod live > mod tests > fn line_width_is_the_bit_pattern_from_rodata()`

```rust
// 接点样式 = 2（`mov esi, 0x2`）。
```
