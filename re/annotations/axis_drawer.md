# Reverse-Engineering Annotations: `src/axis_drawer.rs`

- **Baseline source**: `master @ 670cee9f` (`src/axis_drawer.rs`)
- **Current location**: `src/axis_drawer.rs`
- **Migrated comment lines**: 197 full-line comments (84 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L30`

```rust
//! `axis_drawer.rs` — 原版坐标轴 / 网格绘制（`AxisDrawer::draw`）的**图元级**复原。
//!
//! 复原对象：`AxisDrawer::draw` = **x86 vaddr `0x4e05b0`**（FDE `0x4e05b0..0x4e0c18`，
//! 到下一函数 `0x4e0c20` 间距 `0x670`，含 8 字节填充）。
//!
//! # 这个函数是怎么钉死的（三条独立证据）
//!
//! | 证据 | 内容 | 档位 |
//! |---|---|---|
//! | arm64 2.0.60 的 `.symtab` | `<graphwarrust::axis_drawer::AxisDrawer as godot_core::gen::classes::control::re_export::IControl>::draw` @ arm64 `0x43b400`，长 **1492** 字节；它只调 `Control::get_size`、`CanvasItem::draw_set_transform_full`、`draw_rect_full`、`draw_line_full` | **观测（符号名）** |
//! | x86 侧结构 | `0x4e05b0` 的调用点集合 + 常量集合与 arm64 逐项对上（下表） | **观测（指令 / `.rodata`）** |
//! | 归属 | `.data.rel.ro` 槽 `0x9bb7d0` 的 `R_X86_64_RELATIVE` addend = `0x4e05b0`，该槽被 `0x426100`（一个 `ImplementsGodotVirtual::__virtual_call::virtual_fn` shim）`call`。同族槽 `0x9bb4c8/0x9bb4d0/0x9bb4d8` 指向 `0x4e01f0/0x4e0070/0x4e0130`，这三个函数都 `lea` 到 `.rodata` 的 `"AxisDrawer"`（槽 `0x1c41b7`，长 10） | **观测** |
//!
//! 〔观测〕Android 独立的 IControl 方法符号只见 `draw`。Linux 另注册了
//! `process`，正常分支在归还借用前不读写绘图字段。原版场景中该节点的
//! `is_processing()` 为真，见 `tools/classdb_scene.py`。
//!
//! # 它画什么
//!
//! 一次 `draw` 只画三样东西，**没有文字、没有贴图、没有圆**：
//!
//! | # | 原语 | 次数 | 何时 | 证据 |
//! |---|---|---|---|---|
//! | 1 | `draw_set_transform(pos = size/2, rot = 0, scale = (W/50, -W/50))` | 1 | 无条件 | `0x4e0667`，槽 `0x9bc018` |
//! | 2 | `draw_rect(rect = (-25,-15,50,30), color = 白, filled = true, width = -1, aa = false)` | 1 | 无条件 | `0x4e06ca`，槽 `0x9bc028` + `.rodata` `0x19cc20`/`0x19ed00` |
//! | 3 | `draw_line(...)` | 2 / 20 / 102 | 见 [`AxisMode`] | `0x4e0775` `0x4e0815` `0x4e089f` `0x4e0944` `0x4e09c6` `0x4e0a74` `0x4e0b02` `0x4e0b62` |
//!
//! ⚠️ 容易搞错的地方：**这里没有 `draw_string`**。整数刻度标签不是这个类画的
//! （整个二进制里 `CanvasItem::draw_string` 的 method-bind 根本不存在——`.rodata`
//! 那张 `CanvasItem` 方法名表只有 16 项，见 `docs/16-client.md` §18）。
```

## Item & Inline Reverse-Engineering Comments

### `L32–L34`

```rust
// ---------------------------------------------------------------------------
// 地址
// ---------------------------------------------------------------------------
```

### `L36` — const DRAW_VADDR: u64 = 0x4e05b0

```rust
/// `AxisDrawer::draw` 的 x86-64 虚地址（`objdump` 口径）。Ghidra/REA 地址 = `0x5e05b0`。
```

### `L38` — const DRAW_LEN: u64 = 0x670

```rust
/// 到下一函数 `0x4e0c20` 的间距，含对齐填充。
```

### `L40` — const DRAW_ARM64_VADDR: u64 = 0x43b400

```rust
/// 同一个函数在 arm64 2.0.60 里的地址（`.symtab` 有名字，见模块文档）。
```

### `L42` — const DRAW_ARM64_LEN: u64 = 1492

```rust
/// arm64 侧的函数长度（`readelf -sW` 的 size 列）。
```

### `L45` — const CLASS_NAME: &str = "AxisDrawer"

```rust
/// 类名字面量（`downcast` 用）：槽 `0x1c41b7`，长 **10**（`0x4e0692` 的 `mov $0xa,%edx`）。
```

### `L48–L50`

```rust
// ---------------------------------------------------------------------------
// 常量表 —— 每一条都给出 `.rodata` 槽地址（`f32`，小端）
// ---------------------------------------------------------------------------
```

### `L52` — const X_MIN: f32 = -25.0

```rust
/// 棋盘 x 下界 `-25.0f32`。槽 `0x1b9670`，`movss` @ `0x4e087a` / `0x4e0999` / `0x4e0a54` / `0x4e0b3a`。
```

### `L54` — const X_MAX: f32 = 25.0

```rust
/// 棋盘 x 上界 `25.0f32`。槽 `0x1b9b8c`，`movss` @ `0x4e09a1` / `0x4e0a5c` / `0x4e0b42`。
```

### `L56` — const Y_MIN: f32 = -15.0

```rust
/// 棋盘 y 下界 `-15.0f32`。槽 `0x1bb818`，`movss` @ `0x4e0755` / `0x4e0872` / `0x4e0924` / …
```

### `L58` — const Y_MAX: f32 = 15.0

```rust
/// 棋盘 y 上界 `15.0f32`。槽 `0x1b9268`，`movss` @ `0x4e0760` / `0x4e0882` / `0x4e092f` / …
```

### `L61–L62` — const BOARD_RECT: Rect2 = Rect2

```rust
/// 背景矩形 `Rect2(-25, -15, 50, 30)`：16 字节槽 `0x19cc20`
/// （`00 00 c8 c1` / `00 00 70 c1` / `00 00 48 42` / `00 00 f0 41`），`movaps` @ `0x4e069f`。
```

### `L68` — const BOARD_COLOR: Color = Color::new(1.0, 1.0, 1.0, 1.0)

```rust
/// 背景色 `Color(1,1,1,1)`：槽 `0x19ed00`，`lea` @ `0x4e06ab`。**观测**
```

### `L71–L72` — const MINOR_COLOR: Color = Color::new(0.9, 0.9, 0.9, 1.0)

```rust
/// 细网格色 `Color(0.9, 0.9, 0.9, 1.0)`：槽 `0x19eba0`（`66 66 66 3f` ×3 + `00 00 80 3f`），
/// `movaps` @ `0x4e0746` / `0x4e07e6`。**观测**
```

### `L75–L76` — const MAJOR_COLOR: Color = Color::new(0.7, 0.7, 0.7, 1.0)

```rust
/// 粗网格色 `Color(0.7, 0.7, 0.7, 1.0)`：槽 `0x19d5f0`（`33 33 33 3f` ×3 + `00 00 80 3f`），
/// `movaps` @ `0x4e0866` / `0x4e0915` / `0x4e0a45`。**观测**
```

### `L79–L80` — const AXIS_COLOR: Color = Color::new(0.2, 0.2, 0.2, 1.0)

```rust
/// 主轴线色 `Color(0.2, 0.2, 0.2, 1.0)`：槽 `0x19c430`（`cd cc 4c 3e` ×3 + `00 00 80 3f`），
/// `movaps` @ `0x4e0aa6`。**观测**
```

### `L83` — const GRID_WIDTH: f32 = 0.05

```rust
/// 网格线宽 `0.05f32`：槽 `0x1ba860`（`cd cc 4c 3d`），`movss` @ `0x4e076b` / `0x4e080b` / …
```

### `L85` — const AXIS_WIDTH: f32 = 0.075

```rust
/// 主轴线宽 `0.075f32`：槽 `0x1ba864`（`9a 99 99 3d`），`movss` @ `0x4e0aef` / `0x4e0b4f`。
```

### `L87–L88` — const RECT_WIDTH: f32 = -1.0

```rust
/// `draw_rect` 的 `width` 参数 `-1.0f32`：槽 `0x1b9d08`，`movss` @ `0x4e06b7`。
/// （`filled = true` 时引擎忽略它，但原版确实传了 `-1`。）
```

### `L91` — const SCALE_DIVISOR: f32 = 50.0

```rust
/// 缩放分母 `50.0f32`（= [`X_MAX`] − [`X_MIN`]）：槽 `0x1b9fc8`，`divss` @ `0x4e0639`。
```

### `L93` — const HALF: f32 = 0.5

```rust
/// 居中系数 `0.5f32`：槽 `0x1ba128`，`mulss` @ `0x4e0659` / `0x4e065d`。
```

### `L95` — const Y_FLIP: f32 = -0.0

```rust
/// 让 y 轴朝上的取反：`movaps` 读 16 字节 `-0.0`（槽 `0x19e880`）再 `xorps` @ `0x4e0641`/`0x4e0648`。
```

### `L97` — const ROTATION: f32 = 0.0

```rust
/// 旋转角 `0.0f32`（`xorps %xmm2,%xmm2` @ `0x4e0661`）。
```

### `L99` — const ANTIALIASED: bool = false

```rust
/// `draw_*` 的 `antialiased` 参数恒为 `false`（每个调用点之前都有 `xor %edx,%edx`）。
```

### `L102` — const MINOR_STEP: i32 = 1

```rust
/// 细网格间隔（棋盘单位）：x 循环从 `r12d = -25`（`mov $0xffffffe7` @ `0x4e06eb`）到 `+25`。
```

### `L104` — const MAJOR_STEP: i32 = 5

```rust
/// 粗网格间隔（棋盘单位）：`lea ebx,[rax+4]` + 每轮 `add eax,5`（`0x4e08c0`、`0x4e08e5`）。
```

### `L107–L109`

```rust
// ---------------------------------------------------------------------------
// 基础类型（只描述"要画什么"，不调引擎）
// ---------------------------------------------------------------------------
```

### `L111` — struct Vec2

```rust
/// 二维点（`f32`，与 Godot `Vector2` 同域）。
```

### `L124` — struct Color

```rust
/// RGBA（分量已归一化，与 Godot `Color` 同域）。
```

### `L139` — struct Rect2

```rust
/// 轴对齐矩形（与 Godot `Rect2` 同域）。
```

### `L146` — enum Primitive

```rust
/// 原版 `AxisDrawer::draw` 发出的原语。只有三种，一一对应二进制里的三种调用。
```

### `L149` — `enum Primitive`

```rust
/// `CanvasItem::draw_set_transform(position, rotation, scale)`。
```

### `L155` — `enum Primitive`

```rust
/// `CanvasItem::draw_rect(rect, color, filled, width, antialiased)`。
```

### `L163` — `enum Primitive`

```rust
/// `CanvasItem::draw_line(from, to, color, width, antialiased)`。
```

### `L173–L204`

```rust
/// 坐标轴模式。判别值来自 `0x4e06da` / `0x4e06e3` / `0x4e0832` / `0x4e0836` / `0x4e0a9e`：
///
/// ```text
/// movzx eax, byte [self + 0x18]   ; self+0x18 = axis_mode: u8
/// cmp   al, 3   / jne  …          ; == 3 才画细网格
/// cmp   al, 2   / jb   …          ; >= 2 才画粗网格
/// test  al, al  / je   …          ; != 0 才画两条主轴
/// ```
///
/// 4 个变体名出自 `docs/06-verification.md` (6-18.2)（`EveryUnit`、`EveryFive`、
/// `OnlyMain`、`NoAxis`）。**"判别值 = 变体声明顺序"是推断**：`.rodata` 的 serde
/// 字符串块（`0x1c642b` 起）按 `NoAxis`、`EveryFive`、`EveryUnit` 排列，
/// `OnlyMain` 被常量去重到别处（`0x19f3a0`）；所以 `0=NoAxis … 3=EveryUnit`
/// 是从**代码行为**（0 一条线都不画、3 画最细的网格）反推的，缺的是
/// `AxisMode::deserialize` 的跳表到判别值的直接映射。
// # 收敛：本模块**不再定义** `AxisMode`（T78，`docs/06-verification.md` (6-120)，lead 授权改本文件）
//
// 本轮之前这里有**第二份** `AxisMode` 定义（4 变体、`#[repr(u8)]`、derive
// `Clone/Copy/Debug/PartialEq/Eq`），与规范位置
// `crate::graphwar_mode_manager::AxisMode`（同一批变体，多一个 `Default`）重复。
// 原版只有一个 `enum AxisMode`（单态 `0x3cb560`；跳表 `0x1be124` 给 4 个变体名，
// 见 `fixtures/struct_audit2.tsv` 的 `AxisMode` 行）⇒ 这里改成**再导出**，
// 定义只剩 `src/graphwar_mode_manager.rs` 一处。
//
// * 变体集合与判别值**逐项相同**（`NoAxis=0 / OnlyMain=1 / EveryFive=2 / EveryUnit=3`）；
// * derive 取并集 ⇒ 规范位置的 `Default`（`#[default] NoAxis`）现在对本模块可见；
// * 本模块的 6 个绘图用固有项（`ALL`/`from_discriminant`/`draws_minor_grid`/
//   `draws_major_grid`/`draws_main_axis`/`from_raw`）**原样留下**，仍是同一个 crate 里
//   给该类型写的 inherent impl；
// * 界面侧 `graphwar_setup_control.rs` 里那份 `impl AxisMode { const ALL }` **删掉了**
//   （否则同类型两个 `ALL` ⇒ `E0592`）。合并后 `ALL` 只有本模块一处，元素与顺序
//   与合并前两份**逐元素相同** —— 由 `axis_mode_convergence_tests` 钉住。
```

### `L208–L211` — const ALL: [AxisMode; 4] = [
- Scope: `impl AxisMode`

```rust
/// 四个取值，按判别值升序。
///
/// **合并后 `ALL` 只此一处**（T78）：`graphwar_setup_control.rs` 里那份同名常量
/// 已删（两份元素与顺序本来就相同：`NoAxis, OnlyMain, EveryFive, EveryUnit`）。
```

### `L219–L220` — fn from_discriminant(v: u8) -> Option<AxisMode>
- Scope: `impl AxisMode`

```rust
/// 仅接受四种已知枚举值。绘制时按 [`Self::from_raw`] 保留越界分支，
/// 例如原版传 4 或 255 均为 20 条线（四个入口的调用记录见 axis_drawer_truth.jsonl）。
```

### `L225` — fn draws_minor_grid(self) -> bool
- Scope: `impl AxisMode`

```rust
/// `al == 3`：画细网格。
```

### `L230` — fn draws_major_grid(self) -> bool
- Scope: `impl AxisMode`

```rust
/// `al >= 2`：画粗网格。
```

### `L235` — fn draws_main_axis(self) -> bool
- Scope: `impl AxisMode`

```rust
/// `al != 0`：画两条主轴。
```

### `L240` — fn from_raw(v: u8) -> AxisMode
- Scope: `impl AxisMode`

```rust
/// 从 u8 还原并按原版行为绘制（越界值画粗网格及主轴）。
```

### `L244` — `impl AxisMode > fn from_raw(v: u8) -> AxisMode`

```rust
// 越界：`==3` 不成立、`>=2` 成立、`!=0` 成立 ⇒ 只画粗网格 + 轴。
```

### `L250–L252`

```rust
// ---------------------------------------------------------------------------
// 绘制计划
// ---------------------------------------------------------------------------
```

### `L254–L257` — fn unit_px(size: Vec2) -> f32

```rust
/// 一个棋盘单位在画布上的像素数（= `size.x / 50`）。
///
/// 指令：`movss xmm1, [size.x]; divss xmm1, [0x1b9fc8 = 50.0]` @ `0x4e1743`（effect）
/// / `0x4e0639`（axis）。
```

### `L262–L269` — fn axis_primitives(mode: AxisMode, size: Vec2) -> Vec<Primitive>

```rust
/// `AxisDrawer::draw` 的完整图元清单。顺序与二进制完全一致。
///
/// 1. `draw_set_transform`（`0x4e0667`）
/// 2. `draw_rect`（`0x4e06ca`）
/// 3. 细网格：竖直 `x = -25..=25`（51 条）+ 水平 `y = -15..=15`（31 条）——仅 `EveryUnit`
/// 4. 粗网格：左边界 `x=-25` 1 条 + 竖直 `x = -20..=25` 10 条 + 下边界 `y=-15` 1 条
///    + 水平 `y = -10..=15` 6 条（= 20 条）——`>= EveryFive`
/// 5. 主轴：`x=0` 竖线 + `y=0` 横线——`!= NoAxis`
```

### `L276` — fn emit_primitives(mode: AxisMode, size: Vec2, mut emit: impl FnMut(Primitive))

```rust
// 原版在循环内直接向 CanvasItem 发出调用。仅静态查询需要物化 Vec。
```

### `L280` — `fn emit_primitives(mode: AxisMode, size: Vec2, mut emit: impl FnMut(Primitive))`

```rust
// ① 变换：原点搬到画布中心；scale = (W/50, -W/50) ⇒ 棋盘坐标直接当世界坐标用。
```

### `L287` — `fn emit_primitives(mode: AxisMode, size: Vec2, mut emit: impl FnMut(Primitive))`

```rust
// ② 白底。
```

### `L296` — `fn emit_primitives(mode: AxisMode, size: Vec2, mut emit: impl FnMut(Primitive))`

```rust
// ③ 细网格：x 从 -25 到 +25（含），y 从 -15 到 +15（含）。
```

### `L310–L311` — `fn emit_primitives(mode: AxisMode, size: Vec2, mut emit: impl FnMut(Primitive))`

```rust
// ④ 粗网格。原版把**左边界**和**下边界**单独画一次（`0x4e089f`、`0x4e09c6`），
//    循环起点是 -20 / -10（`mov $0xffffffe8` / `mov $0xfffffff2`，再 `lea ebx,[rax+4]`）。
```

### `L313` — inline: `emit(vline(X_MIN, MAJOR_COLOR, GRID_WIDTH));`

```rust
// 0x4e089f
```

### `L319` — inline: `emit(hline(Y_MIN, MAJOR_COLOR, GRID_WIDTH));`

```rust
// 0x4e09c6
```

### `L327` — `fn emit_primitives(mode: AxisMode, size: Vec2, mut emit: impl FnMut(Primitive))`

```rust
// ⑤ 两条主轴，线更粗、色更深。
```

### `L329` — `fn emit_primitives(mode: AxisMode, size: Vec2, mut emit: impl FnMut(Primitive))`

```rust
// 纵轴 x=0：`xmm1=-15, xmm3=+15, xmm0=xmm2=0` @ 0x4e0ada..0x4e0b02
```

### `L337` — `fn emit_primitives(mode: AxisMode, size: Vec2, mut emit: impl FnMut(Primitive))`

```rust
// 横轴 y=0：`xmm0=-25, xmm2=+25, xmm1=xmm3=0` @ 0x4e0b3a..0x4e0b62
```

### `L348` — fn vline(x: f32, color: Color, width: f32) -> Primitive

```rust
/// 竖直网格线 `x = x`，`y` 走满 `[Y_MIN, Y_MAX]`（`xmm1 = -15`、`xmm3 = +15`）。
```

### `L359` — fn hline(y: f32, color: Color, width: f32) -> Primitive

```rust
/// 水平网格线 `y = y`，`x` 走满 `[X_MIN, X_MAX]`（`xmm0 = -25`、`xmm2 = +25`）。
```

### `L370–L375` — fn line_count(mode: AxisMode) -> usize

```rust
/// 某个模式下 `draw_line` 的**条数**（不构造图元，便于断言）。
///
/// * `NoAxis` → 0
/// * `OnlyMain` → 2
/// * `EveryFive` → 2 + (1+10) + (1+6) = 20
/// * `EveryUnit` → 20 + 51 + 31 = 102
```

### `L383` — inline: `let v = 1 + (X_MAX as i32 - X_MIN as i32) / MAJOR_STEP;`

```rust
// 左边界 + 循环
```

### `L393–L395`

```rust
// ---------------------------------------------------------------------------
// 活体容器读取接缝（Wave 4 Slice 2：供 GraphwarPlane 推送 ModeManager::axis_mode）
// ---------------------------------------------------------------------------
```

### `L397` — trait AxisDrawerHost

```rust
/// `AxisDrawer` 绘制原语宿主：将 [`axis_primitives`] 的三条 `CanvasItem` 原语落到真实节点或测试记录器。
```

### `L411–L414` — struct AxisDrawerCore

```rust
/// 原版 `AxisDrawer` 的活体纯 Rust 内核。
///
/// 原版 `AxisDrawer` 仅持有一个 `axis_mode: AxisMode` 字段（由 `GraphwarPlane::draw`
/// 每帧从 `GraphwarModeManager` 同步写入），并在 `draw` 中按该模式发出白底与网格线。
```

### `L421` — fn new() -> Self
- Scope: `impl AxisDrawerCore`

```rust
/// 构造默认实例（`AxisMode::NoAxis`）。
```

### `L426` — fn set_axis_mode(&mut self, mode: AxisMode)
- Scope: `impl AxisDrawerCore`

```rust
/// 写入当前坐标轴模式（对应 `GraphwarPlane::draw` 末尾向 `AxisDrawer` 写模式字段）。
```

### `L431` — fn axis_mode(&self) -> AxisMode
- Scope: `impl AxisDrawerCore`

```rust
/// 读取当前坐标轴模式。
```

### `L436` — fn sync_from_mode_manager(
- Scope: `impl AxisDrawerCore`

```rust
/// 直接从活体 `GraphwarModeManager` 拉取 `axis_mode` 并更新自身状态。
```

### `L445` — fn draw_primitives(&self, size: Vec2) -> Vec<Primitive>
- Scope: `impl AxisDrawerCore`

```rust
/// 生成当前模式下的完整图元清单。
```

### `L450` — fn draw(&self, size: Vec2, host: &mut dyn AxisDrawerHost)
- Scope: `impl AxisDrawerCore`

```rust
/// 执行一次 `AxisDrawer::draw`，按原版顺序向宿主发出全部图元。
```

### `L476` — const _: () =

```rust
// 判别值 = 变体声明顺序（见 [`AxisMode`] 的档位说明）。
```

### `L484–L492` — mod axis_mode_convergence_tests

```rust
// ---------------------------------------------------------------------------
// T78 收敛的 pin 测试（`docs/06-verification.md` (6-120)，lead 授权改本文件）
//
// 本轮把本模块那份 `pub enum AxisMode` 删了、改成 `pub use crate::graphwar_mode_manager::AxisMode;`，
// 同时把 `graphwar_setup_control.rs` 里重复的 `const ALL` 删掉（只留本模块这份）。
// 下面这一组是"行为风险"的护栏：变体集合、判别值、`ALL` 的元素与顺序、三个
// `draws_*` 判据、`from_discriminant`/`from_raw` 两个方向的映射，逐项钉住 ——
// 收敛前它们分散在两个类型上，收敛后必须**一模一样**。
// ---------------------------------------------------------------------------
```

### `L497` — fn axis_mode_is_the_canonical_type()
- Scope: `mod axis_mode_convergence_tests`

```rust
/// **唯一定义**：本模块的 `AxisMode` 就是规范位置那一个类型（类型同一性，编译期）。
```

### `L512` — fn axis_mode_discriminants_are_unchanged()
- Scope: `mod axis_mode_convergence_tests`

```rust
/// 判别值逐项（E6 读数 `0x3cb560` / 跳表 `0x1be124`，**逐位**）。
```

### `L519` — `mod axis_mode_convergence_tests > fn axis_mode_discriminants_are_unchanged()`

```rust
// 界面侧的 `as_u8`（impl 在 `graphwar_setup_control.rs`）与 `as u8` 必须同值。
```

### `L525–L526` — fn axis_mode_all_survives_the_convergence()
- Scope: `mod axis_mode_convergence_tests`

```rust
/// `ALL`：元素与顺序 = 判别值升序。合并前**两份** `ALL` 的写法是
/// `[NoAxis, OnlyMain, EveryFive, EveryUnit]`，这里把它当**合并前的真值**硬编码。
```

### `L542` — fn axis_mode_from_discriminant_covers_the_whole_u8_domain()
- Scope: `mod axis_mode_convergence_tests`

```rust
/// `from_discriminant`：4 个合法值双向一致；越界 ⇒ `None`（256 个值全扫）。
```

### `L558–L559` — fn axis_mode_from_raw_keeps_the_original_fallback_branch()
- Scope: `mod axis_mode_convergence_tests`

```rust
/// `from_raw`（越界兜底）：原版三条判断是 `==3` / `>=2` / `!=0` ⇒ 越界值
/// （4..=255）**画轴、画粗网格、不画细网格** = `EveryFive`。
```

### `L574` — fn axis_mode_draw_predicates_are_unchanged()
- Scope: `mod axis_mode_convergence_tests`

```rust
/// 三个 `draws_*` 判据逐变体（= 二进制里的 `al == 3` / `al >= 2` / `al != 0`）。
```

### `L577` — const TABLE: [(AxisMode, bool, bool, bool); 4] = [
- Scope: `mod axis_mode_convergence_tests > fn axis_mode_draw_predicates_are_unchanged()`

```rust
// (变体, 细网格, 粗网格, 主轴)
```

### `L591–L592` — fn axis_line_counts_are_unchanged_by_the_convergence()
- Scope: `mod axis_mode_convergence_tests`

```rust
/// 画出来的线数（`_scaffold/axis_drawer_class.rs` 的验收表就是这四个数，
/// 收敛后必须不变：0 / 2 / 20 / 102）。
```

### `L603–L604` — `mod axis_mode_convergence_tests > fn axis_line_counts_are_unchanged_by_the_convergence()`

```rust
// `axis_primitives` 除了线还有**两条固定图元**：`draw_set_transform`（`0x4e0667`）
// 与白底 `draw_rect`（`0x4e06ca`）⇒ 图元总数 = 2 + 线数。
```

### `L613–L614` — fn axis_mode_default_comes_from_the_canonical_side()
- Scope: `mod axis_mode_convergence_tests`

```rust
/// `Default` 现在从规范位置来（收敛前本模块那份**没有** `Default`）——
/// 这是 derive 并集的可见效果，钉住它免得有人以为默认值变了。
```

### `L621`

```rust
// 节点类和 IControl 回调归属 axis_drawer。GDScript 诊断方法留在 _scaffold。
```

### `L638` — `mod node_class > struct AxisDrawer`

```rust
// 仅供客户端自检。累计实际发出的调用，避免为计数再生成一遍图元。
```

### `L643–L645` — impl AxisDrawer
- Scope: `mod node_class`

```rust
// 〔观测〕原版 27:1 有独立的 InherentImpl。Linux 0x4e76c0 在
// 0x9c0f28 的两张表各放入一个空回调 0x500570，0x4e70c0 登记
// 0x40e6b0。玩家版也要生成这组入口，见 fixtures/gdext_registration.tsv。
```

### `L660` — fn process(&mut self, _delta: f64)
- Scope: `mod node_class > impl IControl for AxisDrawer`

```rust
/// Linux 0x4e01f0 → 0x42f010。入树后处理帧已启用，正常路径只借用再归还实例。
```

### `L663` — fn draw(&mut self)
- Scope: `mod node_class > impl IControl for AxisDrawer`

```rust
/// Linux 0x4e05b0 / Android 0x43b400 / macOS x86_64 0x128650、arm64 0x16ab6c。
```
