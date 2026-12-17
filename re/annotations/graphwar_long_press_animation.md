# Reverse-Engineering Annotations: `src/graphwar_long_press_animation.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_long_press_animation.rs`)
- **Current location**: `src/graphwar_long_press_animation.rs`
- **Migrated comment lines**: 252 full-line comments (109 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L107`

```rust
//! `graphwar_long_press_animation` —— 原版 `src/graphwar_long_press_animation.rs` 的还原
//!
//! 按 `AGENTS.md` §0：目标是**还原源码**，不是"写得像"。每个条目都能指到
//! **反汇编地址**或**符号表真名**；指不到的写 `未知` 并说明缺什么证据。
//!
//! 默认写 ELF 虚地址，Ghidra/REA 地址需加 `0x100000`。Windows 地址另标 RVA。
//!
//! ## 0. 这个模块是什么（一句话 + 证据档）
//!
//! `GraphwarLongPressAnimation` 是一个 `Control` 子类（`IControl`，见
//! [`TRAIT_IMPLS`]）。`ready` 设层级，`process` 在运行中请求重绘。`draw` 读启动时刻，
//! 算出一个旋转角，画**两条弧**（黑底 + 白层），严格超过一圈（0.5 s）后
//! 把自己的启动时刻写成哨兵，动画结束。
//! 〔绘制结构 = 观测（`0x4d8100` 逐指令）；「长按进度环」这类**用途**描述 = 推断〕
//!
//! ## 1. 名字从哪来
//!
//! 只有 `draw` 在 `fixtures/name_to_addr.tsv` 里是 `唯一锚`
//! （`0x4d8100`，锚 `src/graphwar_long_press_animation.rs:52:55`，4 个双向唯一锚）。
//! 其余名字来自**同版本 arm64 2.0.60 的 `.symtab`**：
//!
//! ```text
//! .reference/x/arm64/lib/arm64-v8a/libgraphwarrust.so
//! <GraphwarLongPressAnimation as godot_core::…::IControl>::draw   @0x4d44f4 (980 B)
//! <GraphwarLongPressAnimation as GodotClass>::class_id             @0x4be98c (64 B)
//! ```
//!
//! ## 2. 2.0.60 的三个虚回调
//!
//! 〔观测〕Android 独立的 IControl 符号只见 `draw`。Windows COFF 还保留
//! `ready`、`process`，Linux 的代码在虚派发包装内。见 `tools/long_press_callbacks.py`。
//! 2024 年符号表还记有 `start`、`stop`，它们在目标版本中的源码边界未证。
//!
//! ## 3. panic 锚（x86 与 arm64 **同值**；Location 是编译期常量）
//!
//! ```text
//! 位置                                          x86 引用函数
//! src/graphwar_long_press_animation.rs:10:10     0x4bd430
//!                                    :17:1       0x4bd650 / 0x4bda50 / 0x4d7bc0 / 0x4d7d40
//!                                    :31:1       0x4bd800
//!                                    :52:55      0x4d8100  ← draw
//!                                    :52:86      0x4d8100
//!                                    :53:56      0x4d8100
//!                                    :53:87      0x4d8100
//! ```
//!
//! `:10:10`/`:17:1`/`:31:1` 与 `graphwar_button` 的 `:14:10`/`:83:1`/`:111:1`
//! 同构：都是 gdext 样板（derive / 两个 `#[godot_api]` 块）的 `expect`。
//! **真正的 `draw` 有 4 个锚，两两成对**（`:52:55`+`:52:86`、`:53:56`+`:53:87`）
//! ⇒ 源码第 52、53 行各有**两个** `.expect()`（`Option`/`Result` 连续解包）。
//! 二进制里对应 4 条 panic 出口：`0x4d8522` / `0x4d852f` / `0x4d855e` / `0x4d856b`。
//!
//! ## 4. `draw` 的完整结构（**观测**：`0x4d8100`，1232 B）
//!
//! ```text
//! 4d810d  eax = [rdi+0x20]                  ; 启动时刻的 nanos
//! 4d8110  cmp eax, 0x3b9aca00 ; je 4d8514   ; == 1e9 ⇒ 没在动画，直接返回
//! 4d811e  [rsp+0x78] = [rdi+0x18] ; [rsp+0x80] = eax     ; 组一个 Instant 到栈上
//! 4d8168 / 4d820c  get_parent() × 2，分别按 Control 解包 (0x448f90)
//! 4d81c1 / 4d8265  父 Control 的 get_position() / get_size()
//! 4d82a1  DisplayServer::window_get_size(0).x
//! 4d8331  本节点 get_global_position().x（在比较之前）
//! 4d82b2  … 见下面的算术
//! 4d83a0  call *[0x9bafe8]  on [rsp+0x78]    ; = Instant::elapsed()（只吃启动时刻）
//! 4d83fb  (double)nanos / 1e9 + (double)secs ; = elapsed（秒，f64）
//! 4d8407  ×2 ; ×2 ; ×π                       ; = elapsed * 4π  ← 角度
//! 4d8485  draw #1  (rdx = Color{0,0,0,1})     ; 黑
//! 4d84ed  draw #2  (rdx = Color{1,1,1,1})     ; 白
//! 4d8503  if (angle > 2π) [rdi+0x20] = 1e9    ; 结束（下一次进来就走 4d8115 返回）
//! ```
//!
//! 父控件位置为 `p`、尺寸为 `s`，主窗口宽度为 `n`，本节点全局横坐标为 `c`。
//! 加法按寄存器依赖分组。保留 `s1/3` 和半高减半线宽两个量，以免舍入误差改变末位。
//!
//! ```text
//! width = s1 / 3.0
//! half = 0.5 * width
//! radius = s1 * 0.5 - half
//! y = p1 + s1 * 0.5
//! x = if (float)(n/2) > c { p0 + (s0/10 + (half + (s0 + radius))) }
//!     else                { p0 - (s0/10 + (half + radius)) }
//! extra = 0.2 * width
//! pad = extra / radius
//! #1  黑弧，角度 -pad..angle+pad，线宽 (extra+extra)+width
//! #2  白弧，角度    0..angle，    线宽 width
//! ```
//!
//! 两次调用 `CanvasItem::draw_arc`，点数 30，不抗锯齿。`0x9bc020` 重定位到
//! `0x8abca0`，方法名 `0x19f9d0`。`tools/long_press_oracle.py` 核验各槽、
//! 真实 Control 转型和两组 draw 参数（按 f32 原始位），引擎与时钟边界由桩代替。
//!
//! ## 5. 状态与跨模块接口（观测 + 一处**推断**）
//!
//! 本模块的动画状态是**两个字段**：`+0x18`（`Instant` secs）、
//! `+0x20`（`Instant` nanos）。写它的是**别人**：
//! `GraphwarButton::button_down`（`0x4ef3e8`/`0x4ef3ec`）写 `now`，
//! `GraphwarButton::button_up`（`0x4ef6e9`）写哨兵 `1e9`。
//! 〔观测：两侧指令都已逐条核过〕
//!
//! 按钮 `ready` 以 `AnimationRect` 查到的是 `ColorRect`（`0x3aed10` → `0x448780`），
//! 存放在 `+0`。动画对象属于另一字段 `+0x18`，其实际赋值路径**未知**。
//! 结束阈值为 `angle > 2π`。与按钮持有的 500 ms 数值相符，但未观测到传递时限的指令。
//!
//! ## 6. 未确定项
//!
//! `draw` 之外的注册样板及字段命名仍以单独锚点为准。真实父节点的布局、
//! 长按句柄从何处装入，均不能由模拟输入推出。
```

### `L534–L536`

```rust
//! `draw` 唯一业务入口对应 `0x4d8100`。与原版一样，只在绘制时采样经过的时间。
//! 同一个 `Instant` 来自按钮的第二次读钟。`press`、`advance` 与计数器均为场景验收口。
//! 原版真实父节点的两次解包分别锚定 `:52:55/:52:86` 和 `:53:56/:53:87`。
```

## Item & Inline Reverse-Engineering Comments

### `L109` — struct OrigFn

```rust
/// 原版函数表的一行（地址一律 **ELF 虚地址**）。
```

### `L112` — `struct OrigFn`

```rust
/// 名字。游戏侧用真名，样板用「样板 + 锚行」描述。
```

### `L114` — `struct OrigFn`

```rust
/// x86-64 2.0.60 的 ELF 虚地址。
```

### `L116` — `struct OrigFn`

```rust
/// 函数体字节数。
```

### `L118` — `struct OrigFn`

```rust
/// 该函数引用的 `src/graphwar_long_press_animation.rs` 锚（`line:col`）。
```

### `L120` — `struct OrigFn`

```rust
/// 定名依据。
```

### `L124` — const DRAW: OrigFn = OrigFn

```rust
/// `draw` 的地址（**唯一锚**：`src/graphwar_long_press_animation.rs:52:55`）。
```

### `L133` — const ORIG_FUNCS: &[OrigFn] = &[

```rust
/// 本模块 7 个引用 panic 锚的 x86 函数（1 个是 `draw`，6 个是 gdext 样板）。
```

### `L180` — fn orig_fn(vaddr: u32) -> Option<&'static OrigFn>

```rust
/// 按地址查 [`ORIG_FUNCS`]。
```

### `L185` — struct ArmSym

```rust
/// 同版本 arm64 2.0.60 `.symtab` 里属于本模块的条目（**只用于定名**）。
```

### `L188` — `struct ArmSym`

```rust
/// demangle 后的完整符号名。
```

### `L190` — `struct ArmSym`

```rust
/// arm64 虚地址（**不是** x86 地址）。
```

### `L192` — `struct ArmSym`

```rust
/// arm64 函数体字节数。
```

### `L196` — const ARM64_SYMS: &[ArmSym] = &[

```rust
/// 本模块在 arm64 2.0.60 里的符号。
```

### `L230` — fn arm_sym(name: &str) -> Option<&'static ArmSym>

```rust
/// 按名字查 [`ARM64_SYMS`]（后缀匹配）。
```

### `L235–L238` — const TRAIT_IMPLS: &[&str] = &["IControl", "GodotClass", "ImplementsGodotVirtual"]

```rust
/// `GraphwarLongPressAnimation` 实现的 gdext trait。
///
/// 只有 `IControl`（**不是** `IButton`）⇒ 它是 `Control` 的直接子类，
/// 不继承 `BaseButton` 的虚函数。
```

### `L241` — const CLASS: &str = "GraphwarLongPressAnimation"

```rust
/// 类名（Godot 侧注册名）。
```

### `L244` — const CLASS_NAME_VADDR: u32 = 0x1c4319

```rust
/// `.rodata` 中类名的地址。
```

### `L247` — const CLASS_NAME_LEN: u8 = 26

```rust
/// 类名的字节长度（`(ptr,len)` 自校验：`0x4ff520` 的 `mov len,26`）。
```

### `L250` — const CLASS_NAME_FNS: &[u32] = &[0x4ff520, 0x4ffeb0]

```rust
/// 返回类名 `&str` 的两个小函数（各 64 字节）。
```

### `L253–L256` — const SRC_ANCHORS: &[(&str, u32, u32, &[u32])] = &[

```rust
/// 本模块的 7 个 panic 锚：`(源码位置, line, col, 引用它的 x86 函数)`。
///
/// `draw` 的 4 个锚**两两成对**：`:52:55`+`:52:86`、`:53:56`+`:53:87`
/// ⇒ 源码第 52、53 行各有两个 `.expect()`。
```

### `L272` — const NANOS_PER_SEC: u32 = 1_000_000_000

```rust
/// 1 秒 = `1_000_000_000` ns（`divsd 1e9` @ `0x19eff8`；哨兵 `0x3b9aca00`）。
```

### `L275` — const SENTINEL_NANOS: u32 = NANOS_PER_SEC

```rust
/// 「没在动画」哨兵：`nanos = 1e9`（`0x4d8110` 的 `cmp eax,0x3b9aca00`）。
```

### `L278` — const SPIN_RATE: f64 = 4.0 * std::f64::consts::PI

```rust
/// 角速度：`elapsed * 4π`（`0x4d8407`/`0x4d840b`/`0x4d840f` 的 ×2、×2、×π）。
```

### `L281` — const SPIN_LIMIT: f64 = std::f64::consts::TAU

```rust
/// 结束阈值：`2π`（`0x19fab8`，`0x4d8503` 的 `ucomisd`）。
```

### `L284–L286` — const SPIN_DURATION_SECS: f64 = 0.5

```rust
/// 动画时长（秒）：`SPIN_LIMIT / SPIN_RATE = 0.5`。
///
/// 与 `GraphwarButton` 的长按阈值 500 ms 数值相同〔推断：同一个常量〕。
```

### `L289–L293` — const DRAW_CONSTS: &[(f64, u32, &str)] = &[

```rust
/// `.rodata` 里被 `draw` 读到的常量：`(值, 地址, 指令)`。
///
/// 前四个在 `.rodata` 里是 **f32**（`divss`/`mulss` 用），所以这里记的是
/// 把该 f32 **原样加宽**到 f64 的值（`0.2f32` ≠ `0.2f64`，差 3e-9）；
/// 后三个是 f64。改一个就等于宣称二进制变了。
```

### `L304` — struct Color

```rust
/// 一个 `Color`（Godot 的 RGBA 四 float）。
```

### `L307` — `struct Color`

```rust
/// 红。
```

### `L309` — `struct Color`

```rust
/// 绿。
```

### `L311` — `struct Color`

```rust
/// 蓝。
```

### `L313` — `struct Color`

```rust
/// 透明度。
```

### `L318` — const BLACK: Color = Color
- Scope: `impl Color`

```rust
/// 第 1 次绘制的颜色：`.rodata` `0x19cf70` = `{0,0,0,1}`（黑）。
```

### `L325` — const WHITE: Color = Color
- Scope: `impl Color`

```rust
/// 第 2 次绘制的颜色：`.rodata` `0x19ed00` = `{1,1,1,1}`（白）。
```

### `L334` — const COLOR_BLACK_VADDR: u32 = 0x19cf70

```rust
/// 第 1 次绘制的颜色常量地址。
```

### `L336` — const COLOR_WHITE_VADDR: u32 = 0x19ed00

```rust
/// 第 2 次绘制的颜色常量地址。
```

### `L339` — struct DrawCall

```rust
/// 一次 `CanvasItem::draw_arc` 调用的实参（`call *[0x9bc020]`，见 §4）。
```

### `L342` — `struct DrawCall`

```rust
/// `xmm0`。
```

### `L344` — `struct DrawCall`

```rust
/// `xmm1`。
```

### `L346` — `struct DrawCall`

```rust
/// `xmm2`。
```

### `L348` — `struct DrawCall`

```rust
/// `xmm3`。
```

### `L350` — `struct DrawCall`

```rust
/// `xmm4`。
```

### `L352` — `struct DrawCall`

```rust
/// `xmm5`。
```

### `L354` — `struct DrawCall`

```rust
/// `rdx` 指向的颜色。
```

### `L356` — `struct DrawCall`

```rust
/// `esi`（两次都是 `0x1e`）。
```

### `L358` — `struct DrawCall`

```rust
/// `ecx`（两次都是 `0`）。
```

### `L362–L365` — struct SpinState

```rust
/// 本模块的动画状态：`+0x18`（secs）/ `+0x20`（nanos）。
///
/// 初值由 `GraphwarButton::init`/`button_up` 写哨兵；
/// `GraphwarButton::button_down` 写 `Instant::now()`。
```

### `L368` — `struct SpinState`

```rust
/// `[+0x18]`。
```

### `L370` — `struct SpinState`

```rust
/// `[+0x20]`。
```

### `L375` — const STOPPED: SpinState = SpinState
- Scope: `impl SpinState`

```rust
/// 没在动画时的状态（`nanos == 1e9`）。
```

### `L381` — fn started(secs: u64, nanos: u32) -> SpinState
- Scope: `impl SpinState`

```rust
/// 由 `button_down` 写入的启动时刻。
```

### `L386` — fn is_running(self) -> bool
- Scope: `impl SpinState`

```rust
/// `draw` 的第一条判定（`0x4d8110`）：`nanos == 1e9` ⇒ 直接返回。
```

### `L391` — fn stopped(self) -> SpinState
- Scope: `impl SpinState`

```rust
/// `draw` 的收尾（`0x4d850d`）：只写 nanos。
```

### `L400–L402` — fn elapsed_secs(start: SpinState, now_secs: u64, now_nanos: u32) -> f64

```rust
/// `Instant::elapsed()`（`call *[0x9bafe8]` @ `0x4d83a0`）的等价算术。
///
/// 原版把 `(double)nanos / 1e9 + (double)secs` 算成秒（`0x4d83fb`–`0x4d8403`）。
```

### `L404–L405` — `fn elapsed_secs(start: SpinState, now_secs: u64, now_nanos: u32) -> f64`

```rust
// Instant::elapsed() 先得到规范化 Duration，再做 secs + nanos / 1e9。
// 直接在 f64 上减去未借位的纳秒分量，会在 500 ms 边界附近发生偏移。
```

### `L412` — fn spin_angle(elapsed: f64) -> f64

```rust
/// 旋转角：`elapsed * 4π`（`0x4d8407` ×2、`0x4d840b` ×2、`0x4d840f` ×π）。
```

### `L417` — fn is_finished(angle: f64) -> bool

```rust
/// 是否该结束（`0x4d8503` 的 `ucomisd angle, 2π` + `jbe`）。
```

### `L422` — struct Geometry

```rust
/// `draw` 的几何（§4 的算式，逐条对照指令）。
```

### `L425` — `struct Geometry`

```rust
/// 两次绘制共用的 `xmm0`（`v8`，带方向的那一项）。
```

### `L427` — `struct Geometry`

```rust
/// 两次绘制共用的 `xmm1`（`y = p1 + s1 * 0.5`）。
```

### `L429` — `struct Geometry`

```rust
/// `v10 = s1 * 0.5 - 0.5 * (s1 / 3)`（两次绘制共用 `xmm2`）。
```

### `L431` — `struct Geometry`

```rust
/// `s1 / 3`（第 2 次绘制的 `xmm5`）。
```

### `L433` — `struct Geometry`

```rust
/// `0.5 * (s1 / 3)`（`v44`）。
```

### `L435` — `struct Geometry`

```rust
/// `s0 / 10`（`v48`）。
```

### `L437` — `struct Geometry`

```rust
/// `(float)(n / 2) > c` 这个分支条件本身。
```

### `L441` — fn geometry(p: (f32, f32), s: (f32, f32), window_width: i32, global_x: f32) -> Geometry

```rust
/// 按 §4 的算式算几何。`p` 和 `s` 取自父 Control，窗口宽度先做有符号整数除法。
```

### `L467–L469` — fn draw_plan(g: Geometry, angle: f32) -> [DrawCall; 2]

```rust
/// 一帧的绘制计划：`draw` 在「running」时恰画 2 次。
///
/// 直接对应 `0x4d8485`（黑）与 `0x4d84ed`（白）两处调用。
```

### `L471` — `fn draw_plan(g: Geometry, angle: f32) -> [DrawCall; 2]`

```rust
// 0x4d8431..0x4d8464。高度为零时原版也执行 0/0。
```

### `L500` — enum Frame

```rust
/// 一帧 `draw` 的结果。
```

### `L503` — `enum Frame`

```rust
/// `nanos == 1e9` ⇒ 什么都没画（`0x4d8115`）。
```

### `L505` — `enum Frame`

```rust
/// 画了 2 次，且没到终点。
```

### `L507` — `enum Frame`

```rust
/// 画完这一帧后超时 ⇒ 调用方要把 `[+0x20]` 写成 1e9（`0x4d850d`）。
```

### `L511–L514` — fn draw_frame(state: SpinState, now_secs: u64, now_nanos: u32, g: Geometry) -> Frame

```rust
/// `draw` 的完整判据（纯逻辑版）。
///
/// 顺序与原版一致：先判 running（**在算任何东西之前**，`0x4d8110`），
/// 再算 elapsed/angle 并画 2 次，最后判是否该写哨兵（`0x4d8503`）。
```

### `L529–L531` — mod node_class

```rust
// ===========================================================================
// 原版方法体：原版 `GraphwarLongPressAnimation` 的 gdext 节点类（`Control` 子类）（T57 从 `src/graphwar_long_press_animation.rs` 搬回）
// ===========================================================================
```

### `L547` — fn color_of(c: FxColor) -> Color
- Scope: `mod node_class`

```rust
/// 把纯逻辑的 `Color`（RGBA 四个 f32）搬成 Godot 的 `Color`。
```

### `L552–L562` — fn arc_args(call: &DrawCall) -> ((f32, f32), f32, f32, f32, i32, FxColor, f32, bool)
- Scope: `mod node_class`

```rust
/// 一次 `draw_arc` 的形参，**逐个**对应 `DrawCall` 的槽位。
///
/// 形参顺序照 `CanvasItem::draw_arc(center, radius, start_angle, end_angle, point_count,
/// color, width, antialiased)`；槽位对应关系是**推断**（见文件头那张表）：
///
/// ```text
/// xmm0, xmm1 = center（x, y）      xmm2 = radius
/// xmm3       = start_angle         xmm4 = end_angle
/// esi        = point_count         rdx  = color（颜色指针）
/// xmm5       = width               ecx  = antialiased
/// ```
```

### `L576–L579` — fn split_secs(elapsed: f64) -> (u64, u32)
- Scope: `mod node_class`

```rust
/// 把累加的秒数拆成 `(secs, nanos)`：原版的 `Instant` 是 `(u64 secs, u32 nanos)` 两个字段
/// （`+0x18` / `+0x20`），纯逻辑的 `elapsed_secs` 也按这个形状吃参数。
///
/// 用 `floor` 而不是 `as`：负数 `as u64` 会饱和成 0，而 `floor` 之后再夹一次更直白。
```

### `L592` — struct GraphwarLongPressAnimation
- Scope: `mod node_class`

```rust
/// Linux 0x4d810d 读 +0x20，0x4d811e 取 +0x18。静态类型按 Option<Instant> 推断。
```

### `L627` — fn ready(&mut self)
- Scope: `mod node_class > impl IControl for GraphwarLongPressAnimation`

```rust
/// Linux 0x42db05..0x42db0a，Windows RVA 0x44a6f..0x44a74。
```

### `L632–L633` — fn process(&mut self, _delta: f64)
- Scope: `mod node_class > impl IControl for GraphwarLongPressAnimation`

```rust
/// Linux 0x430c4a..0x430c79，Windows RVA 0x44ab5..0x44ae8。
/// 时间和停止条件由 draw 读取，process 只检查启动时刻是否存在。
```

### `L640–L644` — fn draw(&mut self)
- Scope: `mod node_class > impl IControl for GraphwarLongPressAnimation`

```rust
/// `_draw`：原版 `GraphwarLongPressAnimation::draw`（vaddr `0x4d8100`，1232 B）。
///
/// 顺序与指令一致：先判 `is_running`（`0x4d8110`，`nanos == 1e9` 直接返回），
/// 再算 elapsed/angle 画**两条弧**（`0x4d8485` 黑、`0x4d84ed` 白），
/// 最后判 `angle > 2π` 并写哨兵（`0x4d8503` / `0x4d850d`）。
```

### `L673` — `mod node_class > impl IControl for GraphwarLongPressAnimation > fn draw(&mut self)`

```rust
// `0x4d8115`：没在动画 ⇒ 一个图元都不发。
```

### `L679` — `mod node_class > impl IControl for GraphwarLongPressAnimation > fn draw(&mut self)`

```rust
// `base_mut()` 握着 `&mut self` ⇒ 计数只能在作用域外累加（文件头第 1 条）。
```

### `L699` — `mod node_class > impl IControl for GraphwarLongPressAnimation > fn draw(&mut self)`

```rust
// `0x4d850d`：只写 nanos = 1e9（secs 原样保留）。
```

### `L727–L729` — mod tests
- Scope: `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 单测（**不碰引擎**：只钉住「本类用的是哪份常量/算式」）
// ---------------------------------------------------------------------------
```

### `L734` — fn spin_duration_is_half_a_second()
- Scope: `mod node_class > mod tests`

```rust
/// 时长 = `2π / 4π` = 0.5 s，与 500 ms 长按阈值**数值相同**（推断：同一个常量）。
```

### `L742` — fn sentinel_nanos_marks_the_stopped_state()
- Scope: `mod node_class > mod tests`

```rust
/// 哨兵是 `nanos = 1e9`：`STOPPED` 不跑，`started` 跑，`stopped()` 只改 nanos。
```

### `L754–L756` — fn draw_plan_is_two_arcs_with_the_documented_arguments()
- Scope: `mod node_class > mod tests`

```rust
/// `_draw` 的两条弧：黑 `(-0.2 → angle+0.2)`、白 `(0 → angle)`，点数 30、不抗锯齿。
///
/// 这是验收脚本里「arc_total == 2」那条断言在 Rust 侧的对应物。
```

### `L765` — `mod node_class > mod tests > fn draw_plan_is_two_arcs_with_the_documented_arguments()`

```rust
// xmm0/xmm1 = center、xmm2 = radius —— 两次绘制共用。
```

### `L770` — `mod node_class > mod tests > fn draw_plan_is_two_arcs_with_the_documented_arguments()`

```rust
// 黑：角度两端各外扩 0.2，线宽按 0.2 那圈加粗。
```

### `L774` — `mod node_class > mod tests > fn draw_plan_is_two_arcs_with_the_documented_arguments()`

```rust
// 白：从 0 扫到 angle，线宽是 v4c。
```

### `L781` — fn arc_args_maps_every_slot_without_reordering()
- Scope: `mod node_class > mod tests`

```rust
/// `arc_args` 是**纯搬运**：`DrawCall` 的 8 个槽一个不丢、一个不错位。
```

### `L806` — fn split_secs_round_trips_through_elapsed_secs()
- Scope: `mod node_class > mod tests`

```rust
/// `split_secs` 把累加的 f64 拆成 `(secs, nanos)`，且与 `elapsed_secs` 往返一致。
```

### `L815` — `mod node_class > mod tests > fn split_secs_round_trips_through_elapsed_secs()`

```rust
// 1e9 ns 是哨兵值，绝不能出现在"正在跑"的状态里。
```

### `L820` — fn finish_threshold_is_strictly_greater_than_two_pi()
- Scope: `mod node_class > mod tests`

```rust
/// 0.5 s 正好越过终点：`angle = 0.5 × 4π = 2π`，而判据是**严格大于**。
```
