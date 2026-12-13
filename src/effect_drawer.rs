//! 原版 `EffectDrawer`。Linux 的 `ready`、两个闭包、`process`、构造器、积分与
//! 障碍采样由 `tools/effect_drawer_oracle.py` 串联执行。明确字段见
//! `fixtures/effect_drawer_truth.jsonl` 及 `docs/06-verification.md` §34。
//! `EffectData` 是一组粒子，`Particle` 是组内元素的暂名。
//! 独立单粒子预览和旧几何探针保留在诊断入口，实机走组构造与绘制。
//!

//! # 1. 函数清单（2.0.60 两侧都有物证）
//!
//! x86 是 strip 的，名字来自 **arm64 2.0.60 的 `.symtab`**（`readelf -sW` 全量）：
//!
//! | 原版符号（arm64） | arm64 vaddr / size | x86 vaddr（本模块引用） | 档位 |
//! |---|---|---|---|
//! | `EffectData::new` | `0x44486c` / 1216 | `0x4ea690` | 观测入口，受控随机输入下逐位对照 |
//! | `EffectDrawer::step_effect` | `0x444d2c` / 992 | **`0x4eb450`** | 观测（4 条常量对拍，见 §3） |
//! | `EffectDrawer::draw` | `0x43c578` / 3356 | **`0x4e1520`**（`0x4e1520..=0x4e25af`） | 观测 |
//! | `EffectDrawer::ready` | `0x43d294` / 1204 | **`0x4e25b0`**（`0x4e25b0..=0x4e2a2f`） | 观测 |
//! | `ready::{{closure}}`（`tick_event`） | `0x43d930` / 708 | **`0x4e2a30`**（`0x4e2a30..=0x4e2d4f`） | 观测 |
//! | `ready::{{closure}}`（`effect_info_event`） | `0x43d748` / 488 | **`0x4e2d50`**（`0x4e2d50..=0x4e2f7f`） | 观测 |
//! | `EffectDrawer::process` | `0x43dbf4` / 3004 | **`0x4e2f80`**（`0x4e2f80..=0x4e3acf`） | 观测 |
//!
//! `fixtures/name_to_addr.tsv` 里 `effect_drawer` 有 3 行同名的 `ready`——那不是
//! 三个 `ready` 方法，而是 `ready` **本体 + 它注册的两个闭包**（桥表把
//! `{{closure}}` 后缀剥掉了）：arm64 `.symtab` 明确给出
//! `ready`(1204) + `ready::{{closure}}`(488) + `ready::{{closure}}`(708)。
//!
//! # 2. 它画什么（`draw`，x86 `0x4e1520`）
//!
//! 一个 `draw` = 1 次 `draw_set_transform` + 每个元素按"相位字节"选一种图元：
//!
//! | 原语 | 调用点 | 档位 |
//! |---|---|---|
//! | `draw_set_transform(pos = size/2, rot = 0, scale = (W/50, ±W/50))` | `0x4e17c0` | 观测 |
//! | `draw_circle` ×4 | `0x4e1a23` `0x4e1ef2` `0x4e1fd2` `0x4e2313` | 观测 |
//! | `draw_polygon` ×1 | `0x4e1d8f` | 观测 |
//! | `draw_line` ×2 | `0x4e2104` `0x4e2234` | 观测 |
//!
//! **不含** `draw_texture_rect`（士兵贴图 / 脸 / 帽子）与 `draw_arc`（准备圈）——
//! 全 `.text` 扫描里本函数对这两者的调用点数 = 0，它们分别是
//! `entity_drawer`（`0x4b2890` / `0x4e5400`）与 `0x4b2890` 的事。
//!
//! 相位字节 `[elem+0x28]` 经 `.rodata` 跳表 `0x1c3b8c`（`movsxd rax,[r13+rax*4];
//! add rax,r13; jmp rax` @ `0x4e1932`）分发到 **7 个 case**（表项 0..=6 都落在
//! 本函数体内；7 项以后落到别的函数，说明枚举只有 7 个值）：
//!
//! | 相位 | case 入口 | 图元 | 半径 | 颜色 | 证据 |
//! |---|---|---|---|---|---|
//! | 0 | `0x4e1950` | `draw_circle` | `0.05`（`0x1ba860`） | `(0.6, 0.6, 0.1, α)`（`0x19c930` + 立即数 `0x3dcccccd`） | `0x4e19e1..0x4e1a23` |
//! | 1 | `0x4e1a30` | `draw_polygon` | — | 顶点由 `×0.2` 的两组点构成 | `0x4e1ab8`/`0x4e1aed`/`0x4e1d8f` |
//! | 2 | `0x4e1e20` | `draw_circle` | `0.06`（`0x1b9e98`） | `(0.7, 0.7, 0.0, α)`（`0x1bb820`） | `0x4e1eb1..0x4e1ef2` |
//! | 3 | `0x4e1f00` | `draw_circle` | `0.06` | `(0.7, 0.7, 0.0, α)` | `0x4e1f91..0x4e1fd2` |
//! | 4 | `0x4e1fe0` | `draw_line` | — | `(0.9, 0.9, 0.1, α)`（`0x19c450`） | `0x4e20c9..0x4e2104` |
//! | 5 | `0x4e2110` | `draw_line` | — | `(0.9, 0.9, 0.1, α)` | `0x4e21f9..0x4e2234` |
//! | 6 | `0x4e2240` | `draw_circle` | `0.06` | `(0.1, 0.1, 0.1, 0.7)`（`0x19c440`） | `0x4e22d1..0x4e2313` |
//!
//! 圆 / 线的 `filled = true`、`width = -1.0`、`antialiased = false`；
//! 线的宽度参数 `xmm4 = -1.0`（槽 `0x1b9d08`）。
//!
//! # 3. 时长与时间单位（**本轮最硬的新结论**）
//!
//! 特效**不用毫秒、不用秒，用 u32 tick**，而且 tick 与秒的换算是 **60 tick = 1 秒**：
//!
//! | 量 | 值 | 证据 |
//! |---|---|---|
//! | tick/秒 | `60.0f64`（槽 `0x19f918`） | `mulsd` @ `0x4eb481`（`step_effect`）、`0x4eb5b4` |
//! | 固定子步长 | `1/600 s`（`0x3f5b4e81b4e81b4f`，槽 `0x19ed20`/`0x19ed28`/`0x19f9f0`） | `mulpd` @ `0x4eb56f`、`mulsd` @ `0x4eb69e`；**全二进制只有 `step_effect` 用这个常量** |
//! | 相位推进量 | `0x258` = **600 tick** | `add wN,wN,#0x258` @ arm64 `0x444da4`/`0x444e44`/`0x444f84`/`0x444fc4`/`0x4450d4`；x86 `add eax,0x258` @ `0x4eb42a`/`0x4eb530` 等 |
//! | tick 事件里的 delta | `1/60 s`（`f64 0.016666666666666666`，槽 `0x19f2a8`） | `0x4e2a30`（`tick_event` 闭包）引用它，然后调 `step_effect` |
//! | 元素字段 | `+0x20` = `start_tick: u32`、`+0x24` = `duration_ticks: u32` | `0x4e1950`：`ecx=[elem+0x20]; eax=[elem+0x24]; edx=eax+ecx; cmp edx,r15d`（`r15d` = 当前 tick，`[rax+0x58]`） |
//!
//! 绘制按粒子 `T+D >= now` 判活，组级回收另有期限。相位 2 和 5 转换时
//! 将 T 加 600。原版 Death/Ash 的组期限为起点加 670，粒子上限为起点加 668。
//!
//! # 4. `ready` / `process`（生命周期接线）
//!
//! `ready` 先尝试缓存障碍和时钟 Rc，再注册两个捕获 Gd 的 24 B 闭包。
//!
//! ```text
//! 0x4e2802  lea rsi,[0x1c4225]  mov edx,0x11  ; "effect_info_event"（17 字节）
//! 0x4e2809  lea r8,[0x95fb50]                 ; 该闭包的 vtable
//! 0x4e281b  call *0x9bb030                    ; GraphwarBackend::subscribe_to_event
//! 0x4e2893  lea rsi,[0x1c4236]  mov edx,0xa   ; "tick_event"（10 字节）
//! 0x4e289a  lea r8,[0x95fb78]                 ; 另一个 vtable
//! 0x4e28ac  call *0x9bb030
//! ```
//!
//! 两张 vtable 的实参函数指针（`.rela.dyn` 的 `R_X86_64_RELATIVE` addend）：
//! `0x95fb70 → 0x4e2d50`（`effect_info_event` 处理）、`0x95fb98 → 0x4e2a30`
//! （`tick_event` 处理 → 调 `step_effect`）。**观测**。
//!
//! `process`（`0x4e2f80`）刷新两个 Rc，取第 14 个模块的记录。
//! `0x3cb080` 在到达起始 tick 时创建组并快进，删除待处理 ID。
//! `0x4e346f` 比较时钟 Rc+0x40 与 1e9（Option<Instant> 的空标记），
//! 只在未暂停时经 `0x444200` 回收组。`0x4e35ec` 总是请求重新绘制。
//! `0x4e3667` 才是耗时阈值比较，`0x19fdc0` 为 `0.005 f64`。
//!
//! # 5. 证据边界
//!
//! 随机数只对齐给定输入，现场种子、跨组遍历顺序、元素尾部 7 字节含义未知。
//! 组字段和单粒子字段分开验证。组内图元几何的证据见 particles 实现。
//! 原版单文件，不另设 particles/runtime 源文件。

// ---------------------------------------------------------------------------
// 地址表
// ---------------------------------------------------------------------------

/// `EffectDrawer::draw` 的 x86 虚地址（Ghidra = `0x5e1520`）。体长 `0x1090`。
pub const DRAW_VADDR: u64 = 0x4e1520;
/// `EffectDrawer::ready` 的 x86 虚地址（Ghidra = `0x5e25b0`）。体长 `0x480`。
pub const READY_VADDR: u64 = 0x4e25b0;
/// `tick_event` 闭包（`ready::{{closure}}`，arm64 `0x43d930`）。体长 `0x320`。
pub const TICK_CLOSURE_VADDR: u64 = 0x4e2a30;
/// `effect_info_event` 闭包（`ready::{{closure}}`，arm64 `0x43d748`）。体长 `0x230`。
pub const INFO_CLOSURE_VADDR: u64 = 0x4e2d50;
/// `EffectDrawer::process` 的 x86 虚地址（Ghidra = `0x5e2f80`）。体长 `0xb50`。
pub const PROCESS_VADDR: u64 = 0x4e2f80;
/// `EffectDrawer::step_effect` 的 x86 虚地址（Ghidra = `0x5eb450`）。
/// Ghidra 把它的跳表分支切成了 0x4eb52e/0x4eb559/… 等"函数"，**那些都是本函数体内**。
pub const STEP_EFFECT_VADDR: u64 = 0x4eb450;
/// `step_effect` 的真实体长（到 `0x4eb81c` 的共同出口为止）。
pub const STEP_EFFECT_LEN: u64 = 0x3cc;

/// arm64 侧同名函数地址（`.symtab` 有名字，可用来复核）。
pub const DRAW_ARM64_VADDR: u64 = 0x43c578;
/// arm64 `step_effect`。
pub const STEP_EFFECT_ARM64_VADDR: u64 = 0x444d2c;
/// Linux `0x3cb184` 调用的组构造器。
pub const EFFECT_DATA_NEW_VADDR: u64 = 0x4ea690;
/// 对应的 Android arm64 入口。
pub const EFFECT_DATA_NEW_ARM64_VADDR: u64 = 0x44486c;

/// 类名字面量（`downcast` 用）：槽 `0x1c1cf5`，长 **41**（`0x4e2e56` 的 `movq $0x29`）。
pub const CLASS_NAME: &str = "graphwarrust::effect_drawer::EffectDrawer";

/// `ready` 里订阅的两个事件名（**观测**：`0x1c4225` 长 17、`0x1c4236` 长 10）。
pub const SUBSCRIBED_EVENTS: [&str; 2] = ["effect_info_event", "tick_event"];

/// `0x4e3667` 比较的 0.005 秒，折为纳秒。
pub const TIME_PROBE_THRESHOLD_NS: u32 = 5_000_000;
/// `process` 打印的探针位置串：`.rodata` `0x1c4240`，长 **24**（`0x4e2fdf` 的 `movq $0x18`）。**观测**
pub const TIME_PROBE_LOCATION: &str = "src/effect_drawer.rs:507";

// ---------------------------------------------------------------------------
// 时间常数（§3）
// ---------------------------------------------------------------------------

/// tick / 秒。槽 `0x19f918`（`00 00 00 00 00 80 4e 40`），`mulsd` @ `0x4eb481` / `0x4eb5b4`。**逐位**
pub const TICKS_PER_SECOND: f64 = 60.0;

/// 物理子步长（秒）。`0x3f5b4e81b4e81b4f` = **1/600**；三个副本 `0x19ed20`、`0x19ed28`、
/// `0x19f9f0`。`mulpd`（两条 f64 一起乘）@ `0x4eb56f`，`mulsd` @ `0x4eb69e`。
///
/// 三步同时在用：`mulsd 60.0`（把 delta 换成 tick）、`mulsd 1/600`（积分子步）、
/// 两者之比 = 每 tick 10 个子步 ⇒ **600 Hz 的固定步长积分**。**逐位**
pub const FIXED_STEP_SECONDS: f64 = 0.001_666_666_666_666_666_8;

/// 相位推进的 tick 数 `0x258` = 600。**逐位**
pub const PHASE_TICKS: u32 = 660_u32 - 60; // 写成算式以强调它不是十进制圆整值

/// 状态字节的"终态位掩码"：`mov ecx,0x5b`（`0x4eb4bb`）/ `mov w11,#0x5b`（arm64 `0x444d94`）。
///
/// `bt ecx, edx` 后 `jb` 跳过的相位 = `{0, 1, 3, 4, 6}`；能推进的是 `{2, 5, 7…}`。
/// **观测（指令）/ 语义为推断**：为什么这 5 个是终态，缺的是原始 `match` 的分支名。
pub const STATE_TERMINAL_MASK: u32 = 0x5b;

/// `tick_event` 闭包交给 `step_effect` 的 delta（秒）= `1/60`。槽 `0x19f2a8`。**逐位**
pub const TICK_DELTA_SECONDS: f64 = 0.016_666_666_666_666_666;

/// 透明度上限 / 衰减系数 `0.9f32`：槽 `0x1b9534`（`66 66 66 3f`），
/// `mulss` @ `0x4e19a6`（`alpha = (1-t) * 0.9`）、`0x4e1bdd`（`alpha = (1 - t/0.9) * 0.9`）。
pub const ALPHA_GAIN: f32 = 0.9;
/// 相位 1 的淡出分母 `0.9`：`divss xmm0, [0x1b9534]` @ `0x4e1bcd`。**逐位**
pub const POLYGON_FADE_DIVISOR: f32 = 0.9;

// ---------------------------------------------------------------------------
// 图元常数
// ---------------------------------------------------------------------------

/// 相位 0 的圆半径 `0.05f32`：槽 `0x1ba860`，`movss` @ `0x4e1a07`。
pub const RADIUS_SMALL: f32 = 0.05;
/// 相位 2/3/6 的圆半径 `0.06f32`：槽 `0x1b9e98`，`movss` @ `0x4e1ed6` / `0x4e1fb6` / `0x4e22f7`。
pub const RADIUS_LARGE: f32 = 0.06;
/// `draw_*` 的 `width` 参数 `-1.0f32`（槽 `0x1b9d08`），每条圆/线都传。
pub const WIDTH_UNUSED: f32 = -1.0;
/// 所有 `draw_*` 的 `antialiased` 恒为 `false`（`xor %ecx,%ecx`）。
pub const ANTIALIASED: bool = false;
/// 绘制变换的缩放分母 `50.0f32`（槽 `0x1b9fc8`，`divss` @ `0x4e1743`）——与 `axis_drawer` 同一个常量。
pub const SCALE_DIVISOR: f32 = 50.0;
/// 居中系数 `0.5f32`（槽 `0x1ba128`，`mulss` @ `0x4e1788` / `0x4e1795`）。
pub const HALF: f32 = 0.5;
/// y 取反用的 `-0.0`（槽 `0x19e880`，`xorps` @ `0x4e175a`）。
pub const Y_FLIP: f32 = -0.0;

// ---------------------------------------------------------------------------
// `EffectData`：元素的**逐字节**布局（stride 0x30 = 48）
// ---------------------------------------------------------------------------

/// 元素步长：`lea r15,[rax+rax*2]` 其中 `rax = len << 4`（`0x4eb471`、`0x4eb475`）⇒ `len × 48`。
pub const EFFECT_STRIDE: u32 = 0x30;

/// 单粒子 `Particle` 的字段偏移（观测，旧模块名沿用 effect_data_offset）。
///
/// | 偏移 | 类型 | 依据 |
/// |---|---|---|
/// | `+0x00` | `f64 × 2`（位置） | `movupd xmm0,[rbx]` @ `0x4eb566`；`movsd [r14+rbp]`/`[r14+rbp+8]` @ `0x4e19cc` |
/// | `+0x10` | `f64 × 2`（速度） | `movupd xmm1,[rbx+0x10]` @ `0x4eb56a`；撞障碍后整体清零 `movupd [r13],xmm0`（`r13 = rbx+0x10`）@ `0x4eb592` |
/// | `+0x20` | `u32`（起始 tick） | `mov ecx,[r14+rbp+0x20]` @ `0x4e1950`；`add eax,0x258; mov [rbx],eax` @ `0x4eb530` |
/// | `+0x24` | `u32`（持续 tick） | `mov eax,[r14+rbp+0x24]` @ `0x4e1955` |
/// | `+0x28` | `u8`（相位） | `movzx eax, byte [r14+rax+0x28]` @ `0x4e1932`（跳表 7 个 case） |
/// | `+0x29..0x2f` | 未知 | 对照排除这 7 字节 |
pub mod effect_data_offset {
    /// 位置 `(x, y)`，两个 `f64`。
    pub const POS: u32 = 0x00;
    /// 速度 `(vx, vy)`，两个 `f64`。
    pub const VEL: u32 = 0x10;
    /// 起始 tick（`u32`）。
    pub const START_TICK: u32 = 0x20;
    /// 持续 tick（`u32`）：`draw` 用它判"这一帧还画不画"。
    pub const DURATION_TICKS: u32 = 0x24;
    /// 相位（`u8`，0..=6）。
    pub const PHASE: u32 = 0x28;
}

/// 二维点（`f64`，与原版 `+0x00`/`+0x10` 两对 `f64` 同域）。
#[derive(Clone, Copy, Debug, PartialEq)]
#[repr(C)]
pub struct Vec2D {
    pub x: f64,
    pub y: f64,
}

impl Vec2D {
    pub const ZERO: Vec2D = Vec2D { x: 0.0, y: 0.0 };
    pub const fn new(x: f64, y: f64) -> Self {
        Self { x, y }
    }
    /// 逐分量乘（原版用 `mulpd` 一次乘两个分量）。
    pub fn scale(self, k: f64) -> Self {
        Self {
            x: self.x * k,
            y: self.y * k,
        }
    }
    /// 逐分量加（原版用 `addpd`）。
    pub fn add(self, o: Vec2D) -> Self {
        Self {
            x: self.x + o.x,
            y: self.y + o.y,
        }
    }
}

/// RGBA（`f32`，与 Godot `Color` 同域）。
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Color {
    pub r: f32,
    pub g: f32,
    pub b: f32,
    pub a: f32,
}

impl Color {
    pub const fn new(r: f32, g: f32, b: f32, a: f32) -> Self {
        Self { r, g, b, a }
    }
    /// 只换 alpha。
    pub fn with_alpha(self, a: f32) -> Color {
        Color { a, ..self }
    }
}

/// 相位 0 的基色 `(0.6, 0.6, 0.1)`：槽 `0x19c930`（两个 `0.6f32`）+ 立即数 `0x3dcccccd`（`0.1f32`）。
pub const COLOR_PHASE0: Color = Color::new(0.6, 0.6, 0.1, 1.0);
/// 相位 2/3 的基色 `(0.7, 0.7, 0.0)`：槽 `0x1bb820` + `mov dword [rsp+0x28], 0`。
pub const COLOR_PHASE23: Color = Color::new(0.7, 0.7, 0.0, 1.0);
/// 相位 4/5 的基色 `(0.9, 0.9, 0.1)`：槽 `0x19c450`（两个 `0.9f32`）+ `0.1f32`。
pub const COLOR_PHASE45: Color = Color::new(0.9, 0.9, 0.1, 1.0);
/// 相位 6 的基色 `(0.1, 0.1, 0.1)`：槽 `0x19c440`（两个 `0.1f32`）+ `0.1f32`。
pub const COLOR_PHASE6: Color = Color::new(0.1, 0.1, 0.1, 1.0);
/// 相位 6 的固定透明度 `0.7f32`：`movss xmm1,[0x1b952c=1.0]; mulss xmm1,[0x1bb820=0.7]` @ `0x4e228a`。
pub const ALPHA_PHASE6: f32 = 0.7;

/// 相位（`+0x28` 那个字节）。7 个值来自跳表 `0x1c3b8c` 的有效项数（0..=6）。**观测**
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum Phase {
    /// 小圆 + `(0.6,0.6,0.1)`。
    CircleSmall = 0,
    /// 多边形（顶点公式未知）。
    Polygon = 1,
    /// 大圆 + `(0.7,0.7,0)`。
    CircleLargeA = 2,
    /// 大圆 + `(0.7,0.7,0)`。
    CircleLargeB = 3,
    /// 线段 + `(0.9,0.9,0.1)`。
    LineA = 4,
    /// 线段 + `(0.9,0.9,0.1)`。
    LineB = 5,
    /// 大圆 + `(0.1,0.1,0.1)`，alpha 固定 0.7。
    CircleDark = 6,
}

impl Phase {
    /// 跳表里有效的 case 数。
    pub const COUNT: usize = 7;

    /// 相位字节 → 变体；`>= 7` 时返回 `None`（原版跳表越界会跳到别的函数，属未定义）。
    pub fn from_byte(v: u8) -> Option<Phase> {
        const ALL: [Phase; Phase::COUNT] = [
            Phase::CircleSmall,
            Phase::Polygon,
            Phase::CircleLargeA,
            Phase::CircleLargeB,
            Phase::LineA,
            Phase::LineB,
            Phase::CircleDark,
        ];
        ALL.iter().copied().find(|p| *p as u8 == v)
    }

    /// `bt 0x5b, phase`：命中的相位在 `step_effect` 里**不推进**。
    pub fn is_terminal(self) -> bool {
        (STATE_TERMINAL_MASK >> (self as u8)) & 1 != 0
    }

    /// 该相位画的圆半径（只有圆相位有值）。
    pub fn circle_radius(self) -> Option<f32> {
        match self {
            Phase::CircleSmall => Some(RADIUS_SMALL),
            Phase::CircleLargeA | Phase::CircleLargeB | Phase::CircleDark => Some(RADIUS_LARGE),
            Phase::Polygon | Phase::LineA | Phase::LineB => None,
        }
    }

    /// 该相位的基色（alpha 由 [`alpha_at`] 决定，相位 6 例外：固定 0.7）。
    pub fn base_color(self) -> Color {
        match self {
            Phase::CircleSmall => COLOR_PHASE0,
            Phase::Polygon => COLOR_PHASE0, // 推断：多边形 case 没有独立的颜色槽，沿用 0x19c930/0x3dcccccd
            Phase::CircleLargeA | Phase::CircleLargeB => COLOR_PHASE23,
            Phase::LineA | Phase::LineB => COLOR_PHASE45,
            Phase::CircleDark => COLOR_PHASE6,
        }
    }
}

// ---------------------------------------------------------------------------
// 粒子与 56 字节特效组统一模型（C-05 收口：EffectData = EffectGroup，元素 = Particle）
// ---------------------------------------------------------------------------

/// 原版 56 字节组为 `EffectData`，`EffectGroup` 是诊断接口沿用的别名。
pub use particles::{EffectData, EffectGroup, Particle};

/// 相位 0 / 2 / 3 的透明度：`max(0, (1 - t) * 0.9)`，`t = 0` 之前恒为 `0.9`。
///
/// 完整指令序列（`0x4e1970..0x4e19b5`）：
/// ```text
/// movss xmm0, [0x1b9534 = 0.9]      ; 默认 0.9
/// sub   edx, ecx                    ; edx = now - start
/// jbe   .keep                       ; now <= start ⇒ 0.9
/// cvtsi2ss xmm0, edx ; cvtsi2ss xmm1, eax(duration)
/// divss  xmm0, xmm1                 ; t
/// movss  xmm1, [0x1b952c = 1.0] ; subss xmm1, xmm0   ; 1 - t
/// mulss  xmm1, [0x1b9534 = 0.9]  ; ×0.9
/// maxss  xmm1, 0                     ; 夹到 >= 0
/// ```
pub fn alpha_at(now_tick: u32, start_tick: u32, duration_ticks: u32) -> f32 {
    if now_tick <= start_tick || duration_ticks == 0 {
        return ALPHA_GAIN;
    }
    let t = (now_tick - start_tick) as f32 / duration_ticks as f32;
    ((1.0 - t) * ALPHA_GAIN).max(0.0)
}

/// 相位 1（多边形）的透明度：`max(0, (1 - t/0.9) * 0.9)`。
/// 指令 @ `0x4e1ba9..0x4e1be4`（分母是 `0.9` 而不是 duration）。**逐位**
pub fn polygon_alpha(t: f32) -> f32 {
    ((1.0 - t / POLYGON_FADE_DIVISOR) * ALPHA_GAIN).max(0.0)
}

// ---------------------------------------------------------------------------
// `step_effect`
// ---------------------------------------------------------------------------

/// `delta`（秒）→ tick 数：`clamp(60 * delta, 0, u32::MAX)`，`cvttsd2si` 截断取整。
///
/// 指令 @ `0x4eb479..0x4eb4a3`：
/// `movsd xmm2,[0x19f918 = 60.0]; mulsd xmm2,xmm0; maxsd xmm1(0),xmm2;
/// movsd xmm10,[0x19f1a0 = 4294967295.0]; minsd; cvttsd2si rax,xmm2`。**逐位**
pub fn ticks_for_delta(delta_seconds: f64) -> u32 {
    let t = TICKS_PER_SECOND * delta_seconds;
    let t = t.max(0.0);
    let t = if t > u32::MAX as f64 { u32::MAX as f64 } else { t };
    t as u32
}

/// 一个「特效元素集合」按 `delta` 推进一帧。
///
/// 复原的是 `EffectDrawer::step_effect`（x86 `0x4eb450`）的**可验证骨架**：
///
/// ```text
/// ticks   = clamp(60 * delta, 0, u32::MAX)        0x4eb479
/// elapsed = now_tick.saturating_sub(ticks)        0x4eb4aa (sub + cmovb 0)
/// for e in effects:
///     快路径（delta <= 0，0x4eb4b7 ja 反向）：
///         若 phase 不是终态（bt 0x5b）且 e.start_tick <= elapsed：
///             phase = 下一相位；e.start_tick += 600     0x4eb4c2 / 0x4eb530
///     慢路径（delta > 0）：按 1/600 s 固定子步长积分——
///         pos += vel * (1/600)                        0x4eb56f mulpd + addpd
///         若 is_obstacle(pos)：vel = (0, 0)            0x4eb585 call + 0x4eb592
///         acc += 1/600 ; 剩余 tick = clamp((delta-acc)*60)   0x4eb59e..0x4eb5d0
/// ```
///
/// `is_obstacle` 是原版对 `graphwar_obstacle_manager` 的**唯一**外部调用
/// （`0x4eb585`，arm64 那侧符号名 = `GraphwarObstacleManager::is_obstacle`）：
/// 这里做成参数，避免本模块依赖别的模块。
///
/// **推断**部分：快路径里"下一相位"的落点（`2 → 3`、其余 `→ 6`）是按
/// `0x4eb4f6`（`mov byte [rbx+rax+0x28],3`）与 `0x4eb507`（`... ,6`）写的；
/// 慢路径里每个相位自己的分支（跳表 `0x1c3bb8`）没有逐条读完，这里统一按
/// "撞了就停 + 到期换相位"表达。
pub fn step_effects<F>(effects: &mut [Particle], now_tick: u32, delta_seconds: f64, mut is_obstacle: F)
where
    F: FnMut(Vec2D) -> bool,
{
    let ticks = ticks_for_delta(delta_seconds);
    let elapsed = now_tick.saturating_sub(ticks);

    if delta_seconds <= 0.0 {
        // 快路径：不积分，只推进到期相位。
        for e in effects.iter_mut() {
            if e.phase.is_terminal() {
                continue;
            }
            if e.start_tick > elapsed {
                continue;
            }
            e.phase = match e.phase {
                Phase::CircleLargeA => Phase::CircleLargeB, // 2 → 3
                _ => Phase::CircleDark,                     // 其余 → 6
            };
            e.start_tick = e.start_tick.wrapping_add(PHASE_TICKS);
        }
        return;
    }

    // 慢路径：固定 1/600 s 子步。
    let mut acc = 0.0_f64;
    for e in effects.iter_mut() {
        loop {
            e.pos = e.pos.add(e.vel.scale(FIXED_STEP_SECONDS));
            if is_obstacle(e.pos) {
                e.vel = Vec2D::ZERO;
            }
            acc += FIXED_STEP_SECONDS;
            // 循环条件是 **f64 比较**（`ucomisd xmm0(delta), xmm3(acc); ja` @ `0x4eb628`），
            // 不是 tick 计数：一帧 1/60 s 正好 10 个子步。
            if !(delta_seconds > acc) {
                break;
            }
        }
        // 子步结束后再按"到期换相位"处理一次（快路径同款）。
        if !e.phase.is_terminal() && e.start_tick <= elapsed {
            e.phase = match e.phase {
                Phase::CircleLargeA => Phase::CircleLargeB,
                _ => Phase::CircleDark,
            };
            e.start_tick = e.start_tick.wrapping_add(PHASE_TICKS);
        }
    }
}

// ---------------------------------------------------------------------------
// 纯 Rust 的绘制宿主和可独立调用的状态入口。
// ---------------------------------------------------------------------------

/// `EffectDrawerCore` 面向引擎（或测试记录器）的宿主接缝。
pub trait EffectDrawerHost {
    fn queue_redraw(&mut self);
    fn draw_set_transform(&mut self, transform: Transform);
    fn draw_circle(
        &mut self,
        center: (f32, f32),
        radius: f32,
        color: Color,
        filled: bool,
        width: f32,
        antialiased: bool,
    );
    fn draw_line(
        &mut self,
        from: (f32, f32),
        to: (f32, f32),
        color: Color,
        width: f32,
        antialiased: bool,
    );
    fn draw_polygon(&mut self, points: &[(f32, f32)], colors: &[Color]);
}

/// 按队伍总览位掩码构造原版 `EffectDrawer::draw` 的画布变换：
/// `position = size * 0.5`，`rotation = 0`，`scale = (flip_x ? -unit : unit, -unit)`。
pub fn board_draw_transform(size_w: f32, size_h: f32, team_overview: u32) -> Transform {
    let unit = size_w / SCALE_DIVISOR;
    let sx = if crate::entity_drawer::team_mirror(team_overview) {
        -unit
    } else {
        unit
    };
    Transform {
        position: (size_w * HALF, size_h * HALF),
        rotation: 0.0,
        scale: (sx, -unit),
    }
}

/// 独立诊断入口。与活体节点共用待处理 ID 谓词、组步进、过期判定与图元。
#[derive(Clone, Debug, Default)]
pub struct EffectDrawerCore {
    pub effects: std::collections::HashMap<u32, EffectData>,
    /// 待创建特效 ID 队列（由 `effect_info_event` 推入，在 `process` 中按 `now >= start_tick` 消费）。
    pub pending_effects: Vec<u32>,
}

impl EffectDrawerCore {
    /// 构造空状态。
    pub fn new() -> Self {
        Self::default()
    }

    /// `effect_info_event` 回调：仅接受 `EffectInfo` 标签（44），其余触发 panic，并将 ID 入队。
    pub fn on_effect_info_event(&mut self, tag: u16, effect_id: u32) {
        assert_eq!(
            tag,
            crate::events::Event::EffectInfo.wire_tag(),
            "EffectDrawer::effect_info_event expects EffectInfo tag"
        );
        self.pending_effects.push(effect_id);
    }

    /// `tick_event` 回调：按单 tick 步长 `1/60 s` 推进全部活跃粒子组。
    pub fn on_tick_event<F>(&mut self, now_tick: u32, mut is_obstacle: F)
    where
        F: FnMut(Vec2D) -> bool,
    {
        for group in self.effects.values_mut() {
            group.step_effect(now_tick, TICK_DELTA_SECONDS, &mut is_obstacle);
        }
    }

    /// 推进所有活跃粒子组（对应原版 `EffectDrawer::step_effect`）。
    pub fn step_effect<F>(&mut self, now_tick: u32, delta_seconds: f64, mut is_obstacle: F)
    where
        F: FnMut(Vec2D) -> bool,
    {
        for group in self.effects.values_mut() {
            group.step_effect(now_tick, delta_seconds, &mut is_obstacle);
        }
    }

    /// 清空全部活跃粒子组（对应 `GraphwarPlane::clear_state` 与断线分支）。
    pub fn clear(&mut self) {
        self.effects.clear();
    }

    /// 执行一次原版 `EffectDrawer::process`：
    /// 1. 断线（`!client_connected`）时清空 `effects` 并 `queue_redraw`；
    /// 2. 在线时消费就绪的 `pending_effects`（创建 `EffectGroup` 并快进 `(now - start) / 60.0`）；
    /// 3. 仅在 `!tick_handler.is_paused()` 时按严格大于 `is_retained_at(now)` 回收过期组；
    /// 4. 无条件调用 `queue_redraw`。
    pub fn process<R>(
        &mut self,
        client_connected: bool,
        effect_mgr: Option<&crate::graphwar_effect_manager::GraphwarEffectManager>,
        obstacle_table: Option<&crate::graphwar_obstacle_manager::GraphwarObstacleManager>,
        tick_handler: Option<&crate::graphwar_tick_handler::GraphwarTickHandler>,
        uniform: R,
        host: &mut dyn EffectDrawerHost,
    ) where
        R: FnMut() -> f64,
    {
        if !client_connected {
            self.effects.clear();
            host.queue_redraw();
            return;
        }
        let (Some(effect_mgr), Some(obstacle_table), Some(tick_handler)) =
            (effect_mgr, obstacle_table, tick_handler)
        else {
            host.queue_redraw();
            return;
        };

        runtime::process_groups(
            &mut self.pending_effects, &mut self.effects, effect_mgr, obstacle_table,
            tick_handler, uniform,
        );
        host.queue_redraw();
    }

    /// 执行一次原版 `EffectDrawer::draw`：发一次棋盘变换，再输出全部活跃组的存活粒子图元。
    ///
    /// 返回本次发出的粒子图元总数（不含首条变换）。
    pub fn draw(
        &self,
        size: (f32, f32),
        team_overview: u32,
        now_tick: u32,
        host: &mut dyn EffectDrawerHost,
    ) -> usize {
        host.draw_set_transform(board_draw_transform(size.0, size.1, team_overview));
        let mut emitted = 0usize;
        for group in self.effects.values() {
            for prim in group.primitives(now_tick) {
                match prim {
                    Primitive::SetTransform(t) => host.draw_set_transform(t),
                    Primitive::Circle {
                        center,
                        radius,
                        color,
                        filled,
                        width,
                        antialiased,
                    } => {
                        host.draw_circle(center, radius, color, filled, width, antialiased);
                        emitted += 1;
                    }
                    Primitive::Line {
                        from,
                        to,
                        color,
                        width,
                        antialiased,
                    } => {
                        host.draw_line(from, to, color, width, antialiased);
                        emitted += 1;
                    }
                    Primitive::Polygon { points, colors } => {
                        host.draw_polygon(&points, &colors);
                        emitted += 1;
                    }
                }
            }
        }
        emitted
    }
}

#[cfg(not(feature = "gdext-bindings"))]
pub type EffectDrawer = EffectDrawerCore;

// ---------------------------------------------------------------------------
// 绘制计划
// ---------------------------------------------------------------------------

/// `EffectDrawer::draw` 的变换（`0x4e17c0`，槽 `0x9bc018`）。
///
/// `position = size * 0.5`、`rotation = 0.0`、`scale = (W/50, ±W/50)`；
/// y 的符号由 `self+0x1f8` 的位掩码决定（`and 0x101` / `test 0x10000` /
/// `cmp 0x1000000` @ `0x4e175f..0x4e1783`），**三个标志的语义未知**（推断：
/// 与 y 轴朝向有关），所以这里把 `flip_y` 作为参数。
pub fn draw_transform(size_w: f32, size_h: f32, flip_y: bool) -> Transform {
    let unit = size_w / SCALE_DIVISOR;
    Transform {
        position: (size_w * HALF, size_h * HALF),
        rotation: 0.0,
        scale: (unit, if flip_y { -unit } else { unit }),
    }
}

/// `draw_set_transform` 的三个参数。
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Transform {
    pub position: (f32, f32),
    pub rotation: f32,
    pub scale: (f32, f32),
}

/// 本模块会发出的原语。只有四种，一一对应二进制里的四种引擎调用。
#[derive(Clone, Debug, PartialEq)]
pub enum Primitive {
    /// `CanvasItem::draw_set_transform(position, rotation, scale)`。
    SetTransform(Transform),
    /// `CanvasItem::draw_circle(position, radius, color, filled, width, antialiased)`。
    Circle {
        center: (f32, f32),
        radius: f32,
        color: Color,
        filled: bool,
        width: f32,
        antialiased: bool,
    },
    /// `CanvasItem::draw_line(from, to, color, width, antialiased)`。
    Line {
        from: (f32, f32),
        to: (f32, f32),
        color: Color,
        width: f32,
        antialiased: bool,
    },
    /// `CanvasItem::draw_polygon(points, colors)`。
    ///
    /// ⚠️ 顶点公式**未知**（见模块文档 §5）：这里只保留"确实调了 draw_polygon"这个事实
    /// 与颜色，顶点一律留空，避免把猜的几何当成观测。
    Polygon {
        points: Vec<(f32, f32)>,
        colors: Vec<Color>,
    },
}

/// 相位 → 图元。返回 `None` 表示"这一帧不画"（已过期）。
///
/// 与 `0x4e1950` 起 7 个 case 的对应关系见模块文档 §2 的表。
pub fn effect_primitive(e: &Particle, now_tick: u32, flip_y: bool, size: (f32, f32)) -> Option<Primitive> {
    if !e.is_alive_at(now_tick) {
        return None;
    }
    let center = (e.pos.x as f32, e.pos.y as f32);
    let alpha = alpha_at(now_tick, e.start_tick, e.duration_ticks);
    let _ = (flip_y, size); // 变换由调用方先发一次，这里不重复

    match e.phase {
        Phase::CircleSmall | Phase::CircleLargeA | Phase::CircleLargeB => Some(Primitive::Circle {
            center,
            radius: e.phase.circle_radius().unwrap(),
            color: e.phase.base_color().with_alpha(alpha),
            filled: true,
            width: WIDTH_UNUSED,
            antialiased: ANTIALIASED,
        }),
        Phase::CircleDark => Some(Primitive::Circle {
            center,
            radius: RADIUS_LARGE,
            color: COLOR_PHASE6.with_alpha(ALPHA_PHASE6),
            filled: true,
            width: WIDTH_UNUSED,
            antialiased: ANTIALIASED,
        }),
        Phase::Polygon => Some(Primitive::Polygon {
            points: Vec::new(), // 未知：顶点公式未复原（§5）
            colors: vec![COLOR_PHASE0.with_alpha(polygon_alpha(e.progress(now_tick)))],
        }),
        Phase::LineA | Phase::LineB => Some(Primitive::Line {
            from: center,
            to: center, // 未知：端点公式未复原（§5），先保留"画在 center 的线"这一事实
            color: COLOR_PHASE45.with_alpha(alpha),
            width: WIDTH_UNUSED,
            antialiased: ANTIALIASED,
        }),
    }
}

/// 整帧的图元清单：1 条变换 + 每个存活元素 1 条图元（顺序同二进制：HashMap 迭代顺序，
/// 原版是 `std::collections::HashMap` 的 RawTable 遍历，`0x4e1830..0x4e1900` 的
/// `pmovmskb`/`tzcnt`/`shl 6` 就是 hashbrown 的控制字节扫描——**迭代顺序不可依赖**）。
pub fn frame_primitives(
    effects: &[Particle],
    now_tick: u32,
    flip_y: bool,
    size: (f32, f32),
) -> Vec<Primitive> {
    let mut out = vec![Primitive::SetTransform(draw_transform(size.0, size.1, flip_y))];
    for e in effects {
        if let Some(p) = effect_primitive(e, now_tick, flip_y, size) {
            out.push(p);
        }
    }
    out
}

// ---------------------------------------------------------------------------
// `process` / `ready` 的可验证事实
// ---------------------------------------------------------------------------

/// `EffectDrawer::process` 做的四件事（`0x4e2f80`）。**观测**（顺序见调用点）。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ProcessStep {
    /// `std::time::Instant::now` — 起一个 `TimeProbe`（`0x4e2f94` 起）。
    StartTimeProbe,
    /// `GraphwarModuleContainer::get_module` ×3 + `[module+0x58]` 取当前 tick（`0x4e30f1` 起）。
    ReadTickFromModule,
    /// `0x3cb080` 消费待处理 ID，`0x444200` 在非暂停帧按组回收。
    RetainAlive,
    /// `CanvasItem::queue_redraw`（`0x4e35ec`，槽 `0x9baa60`）。
    QueueRedraw,
    /// `0x4e3667` 的 `elapsed > 0.005` 慢路径，输出 `src/effect_drawer.rs:507`。
    FinishTimeProbe,
}

/// `process` 的步骤表（**观测**：每个步骤都能指到上面的调用点）。
pub const PROCESS_STEPS: [ProcessStep; 5] = [
    ProcessStep::StartTimeProbe,
    ProcessStep::ReadTickFromModule,
    ProcessStep::RetainAlive,
    ProcessStep::QueueRedraw,
    ProcessStep::FinishTimeProbe,
];

/// `ready` 注册的两个事件（顺序 = 订阅顺序，`effect_info_event` 先）。
pub const READY_SUBSCRIPTIONS: [(&str, u64, u64); 2] = [
    // (事件名, 名字字面量槽, 闭包 vtable 槽)
    ("effect_info_event", 0x1c4225, 0x95fb50),
    ("tick_event", 0x1c4236, 0x95fb78),
];


// ===========================================================================
// 原版方法体：原版 `EffectDrawer` 的 gdext 节点类（`Control` 子类）（T57 从 `src/effect_drawer.rs` 搬回）
// ===========================================================================
#[cfg(feature = "gdext-bindings")]
mod node_class {
//! 原版 Control。同一文件放置节点与行为。Godot 初始化时由父节点在入树前
//! 传入后端弱引用，避免在 `add_child` 内递归借用 GraphwarRootNode。
//! `ready` 的两个闭包各自捕获绘制器，`process` 再查当前客户端。
//! `spawn_effect`、`receive_at`、`step` 和自定义信号只服务独立诊断。
//!
//! # 怎么打开
//!
//! ```text
//! cargo build --release --features gdext-bindings
//! cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
//! godot --headless --path client --import
//! godot --headless --path client --script res://tools/draw_classes_check.gd
//! ```
//!
//! 默认**关闭**：不打开 `gdext-bindings` 时本文件整个不参与编译，crate 仍然零依赖。
//!
//! # 暴露给 GDScript 的契约
//!
//! ```text
//! EffectDrawer : Control
//!   @export flip_y : bool = false        # 原版读 self+0x1f8 的位掩码（语义未知），这里由调用方给
//!
//!   spawn_effect(x, y, phase, duration_ticks) -> int   # 建一个 EffectData，返回 effect_count()
//!   clear_effects() -> void
//!   effect_count() -> int
//!   now_tick() -> int
//!   set_now_tick(t: int) -> void
//!   step(delta_seconds: float) -> int                  # 推进 tick + 物理子步（step_effects）
//!   retain_alive() -> int                              # 丢掉过期元素（推断判据），返回剩下几个
//!   effect_phase(i: int) -> int
//!   effect_alpha(i: int) -> float                      # 走 effect_drawer::alpha_at
//!   set_polygon_placeholder(points: PackedVector2Array) -> void
//!   draw_call_count() / process_call_count() / ready_call_count() -> int
//!   drawn_transform_total() / drawn_circle_total() / drawn_polygon_total() / drawn_line_total() -> int
//!   polygon_skipped_total() -> int                     # "这一帧本来要画多边形但没顶点"的次数
//! ```
//!
//! 后面那串计数是**观测点**：没有它们，headless 里分不清"引擎没调 `_draw`"和"调了但一个图元都没发"。
//!
//! # 写这种类必须知道的几条（`docs/16-client.md` §34.4 实测过，这里只记与本类有关的）
//!
//! 1. **`base_mut()` 是独占借用**（`WithBaseField::base_mut` 返回 `BaseMut<'_, Self>`，握着
//!    `&mut self`）⇒ 循环里既画东西又改 `self.xxx` 编译不过（`E0499`）。本类的做法：
//!    先在**局部变量**里累计计数，`base` 的作用域结束后再写回字段。
//! 2. **不用写 `set_process(true)`**：Godot 4.7 对实现了 `_process` 虚方法的扩展类自己开；
//!    原版 `process` 的证据里也没有这一句。
//! 3. **`draw_*` 只能在 `NOTIFICATION_DRAW` 里调**（引擎侧 `ERR_DRAW_GUARD`）⇒ 本类绝不从
//!    `#[func]` 里发图元，只发 `queue_redraw()`，等引擎回调 `_draw`。
//! 4. **`draw_polygon` 少于 3 个顶点会打印引擎错误**（`CanvasItem::draw_polygon` 的
//!    `ERR_FAIL_COND_MSG`）⇒ 顶点不足时本类**不调**（记到 `polygon_skipped_total`），
//!    而不是"调一下看它抱不抱怨"。



use godot::classes::{Control, IControl};
use godot::prelude::*;
use std::{
    cell::RefCell,
    rc::{Rc, Weak},
};
use crate::graphwar_backend::GraphwarBackend;
use rand::Rng;
use crate::effect_drawer::runtime::EffectRuntime;
use crate::graphwar_effect_manager::EffectType;

use crate::effect_drawer::{self, Color as FxColor, EffectGroup, Particle, Phase, Primitive, Vec2D};

/// 把 `effect_drawer::Color`（RGBA 四个 f32）搬成 Godot 的 `Color`。
fn color_of(c: FxColor) -> Color {
    Color::from_rgba(c.r, c.g, c.b, c.a)
}

/// 把 `(f32, f32)` 搬成 Godot 的 `Vector2`（Godot 4 默认单精度构建，不会掉精度）。
fn v2(p: (f32, f32)) -> Vector2 {
    Vector2::new(p.0, p.1)
}

/// 象限 1 的相位字节上限：`Phase::COUNT - 1`。越界的相位在原版里是跳表越界（未定义），
/// 本类**拒绝**而不是猜一个分支。
const MAX_PHASE_BYTE: i64 = (Phase::COUNT - 1) as i64;

/// 诊断信号的定时单粒子。活体组使用原版的待处理 ID 表。
struct ScheduledEffect {
    id: i64,
    data: Particle,
    announced: bool,
}

impl ScheduledEffect {
    fn visible_at(&self, tick: u32) -> bool {
        tick >= self.data.start_tick && self.data.is_alive_at(tick)
    }
}

fn shared_integer_tick() -> Option<u32> {
    let bus = crate::_scaffold::root_wiring::kernel_bus()?;
    let slot = bus.borrow().wiring().tick_handler()?;
    let tick = slot.borrow().current_tick;
    Some(tick)
}

/// 前三个字段覆盖原版待处理表、Base、组表和两个 Rc。后端引用及其后各项为宿主接线和诊断。
#[derive(GodotClass)]
#[class(base = Control)]
#[repr(C)]
pub struct EffectDrawer {
    pending_effects: Vec<u32>,
    base: Base<Control>,
    runtime: EffectRuntime,

    backend: Option<Weak<RefCell<GraphwarBackend>>>,
    actual_tick_steps: i64,
    /// 绘制时是否翻转纵轴。
    #[export]
    flip_y: bool,

    /// 绘制时是否水平镜像（对应原版队伍总览镜像标志）。
    #[export]
    mirror_x: bool,

    /// 按特效种类累计的本局生成次数（爆炸、死亡、火花、灰烬）。
    spawned_counts: [i64; 4],

    /// 特效组（统一存储为 56 字节 [`EffectGroup`]；`spawn_effect` 构造单粒子组以兼容既有探针契约）。
    effects: Vec<EffectGroup>,
    /// Authoritative EffectInfo records, including future births. Not wall time.
    scheduled: Vec<ScheduledEffect>,
    local_effect_id: u32,
    shared_clock: bool,

    /// 独立运行时的诊断时钟。挂接后端后按缓存的整数时钟读取。
    now_tick: u32,

    /// 多边形占位顶点（`effect_drawer` 模块文档 §5：顶点公式未复原）。
    ///
    /// **顺序无关的调试口**：空 = 不画多边形（原版的几何我们不知道）；给了 ≥3 个点才画。
    polygon_placeholder: Vec<(f32, f32)>,

    /// `_draw` 被引擎调用过几次（观测点）。
    draw_calls: i64,
    /// `_process` 被引擎调用过几次（观测点）。
    process_calls: i64,
    /// `_ready` 被引擎调用过几次（观测点）。
    ready_calls: i64,

    /// 累计发出的 `draw_set_transform` 条数。
    transform_total: i64,
    /// 累计发出的 `draw_circle` 个数。
    circle_total: i64,
    /// 累计发出的 `draw_polygon` 个数。
    polygon_total: i64,
    /// 累计发出的 `draw_line` 条数。
    line_total: i64,
    /// 「这一帧本来要画多边形、但没有顶点可用」的次数（原版这里**会**画一个三角形）。
    polygon_skipped: i64,
}

#[cfg(all(test, target_pointer_width = "64"))]
#[test]
fn linux_drawer_layout() {
    use std::mem::{offset_of, size_of};
    // 本仓 Godot 绑定可能带额外的初始化追踪。原版 Base<Control> 占 24 B。
    let base = size_of::<Base<Control>>();
    assert!(matches!(base, 24 | 32));
    assert_eq!(
        [
            offset_of!(EffectDrawer, pending_effects),
            offset_of!(EffectDrawer, base),
            offset_of!(EffectDrawer, runtime),
            offset_of!(EffectDrawer, backend)
        ],
        [0, 24, 24 + base, 88 + base],
    );
}

#[godot_api]
impl IControl for EffectDrawer {
    fn init(base: Base<Control>) -> Self {
        Self {
            base,
            flip_y: false,
            mirror_x: false,
            spawned_counts: [0; 4],
            effects: Vec::new(),
            scheduled: Vec::new(),
            pending_effects: Vec::new(),
            runtime: EffectRuntime::default(),
            backend: None,
            actual_tick_steps: 0,
            local_effect_id: u32::MAX,
            shared_clock: false,
            now_tick: 0,
            polygon_placeholder: Vec::new(),
            draw_calls: 0,
            process_calls: 0,
            ready_calls: 0,
            transform_total: 0,
            circle_total: 0,
            polygon_total: 0,
            line_total: 0,
            polygon_skipped: 0,
        }
    }

    /// Linux `0x4e25b0`。先订阅 effect_info_event，再订阅 tick_event。
    fn ready(&mut self) {
        self.ready_calls += 1;
        if let Some(backend) = self.backend.as_ref().and_then(Weak::upgrade) {
            self.subscribe(&mut backend.borrow_mut());
        }
    }

    /// Linux `0x4e2f80`。活体粒子只在 tick 回调和初次构造时积分。
    fn process(&mut self, delta: f64) {
        let _probe = crate::time_probe::TimeProbe::new(effect_drawer::TIME_PROBE_LOCATION, false);
        self.process_calls += 1;
        if self.backend.is_none() {
            self.step(delta);
        }
        self.process_groups();
        let now = self.now_tick() as u32;
        let started: Vec<i64> = self
            .scheduled
            .iter_mut()
            .filter_map(|effect| {
                if !effect.announced && effect.visible_at(now) {
                    effect.announced = true;
                    Some(effect.id)
                } else {
                    None
                }
            })
            .collect();
        self.scheduled.retain(|effect| effect.data.is_alive_at(now));
        for id in started {
            self.signals().effect_started().emit(id);
        }
        // Original process queues redraw even when the last group is culled.
        self.base_mut().queue_redraw();
    }

    /// `_draw`：原版 `EffectDrawer::draw`（vaddr `0x4e1520`）。
    ///
    /// 顺序与二进制一致：**先一条** `draw_set_transform`（`0x4e17c0`），然后每个存活元素一条图元。
    /// 图元清单整个来自 [`effect_drawer::frame_primitives`]，本函数只做「Rust 图元 → `draw_*`」。
    fn draw(&mut self) {
        self.draw_calls += 1;
        self.now_tick = self.now_tick() as u32;

        // 尺寸先在**语句内**取完（`base()` 借的是 `&self`，出语句就结束）。
        let size = self.base().get_size();
        let diag_particles: Vec<Particle> = self
            .effects
            .iter()
            .flat_map(|group| group.particles.iter().copied())
            .collect();
        let mut primitives = effect_drawer::frame_primitives(
            &diag_particles,
            self.now_tick,
            self.flip_y,
            (size.x, size.y),
        );
        if self.mirror_x {
            if let Some(Primitive::SetTransform(t)) = primitives.first_mut() {
                t.scale.0 = -t.scale.0;
            }
        }
        for group in self.runtime.groups.values() {
            primitives.extend(group.primitives(self.now_tick));
        }
        for effect in &self.scheduled {
            if effect.visible_at(self.now_tick) {
                if let Some(primitive) = effect_drawer::effect_primitive(
                    &effect.data,
                    self.now_tick,
                    self.flip_y,
                    (size.x, size.y),
                ) {
                    primitives.push(primitive);
                }
            }
        }

        // 顶点公式未复原 ⇒ 纯逻辑给的是空 `points`。调用方给了占位顶点才补上（见文件头对照表）。
        let placeholder = self.polygon_placeholder.clone();
        for prim in primitives.iter_mut() {
            if let Primitive::Polygon { points, .. } = prim {
                if points.is_empty() {
                    *points = placeholder.clone();
                }
            }
        }

        // 计数先在局部变量里累计：`base_mut()` 握着 `&mut self`，那段里碰不到 `self.xxx`
        // （`E0499`，见文件头第 1 条）。
        let mut transform = 0i64;
        let mut circle = 0i64;
        let mut polygon = 0i64;
        let mut line = 0i64;
        let mut skipped = 0i64;

        {
            let mut base = self.base_mut();
            for prim in &primitives {
                match prim {
                    Primitive::SetTransform(t) => {
                        transform += 1;
                        // Godot 4 的后两个参数有默认值 ⇒ gdext 生成 `*_ex(...)` builder。
                        base.draw_set_transform_ex(v2(t.position))
                            .rotation(t.rotation)
                            .scale(v2(t.scale))
                            .done();
                    }
                    Primitive::Circle {
                        center,
                        radius,
                        color,
                        filled,
                        width,
                        antialiased,
                    } => {
                        circle += 1;
                        base.draw_circle_ex(v2(*center), *radius, color_of(*color))
                            .filled(*filled)
                            .width(*width)
                            .antialiased(*antialiased)
                            .done();
                    }
                    Primitive::Line {
                        from,
                        to,
                        color,
                        width,
                        antialiased,
                    } => {
                        line += 1;
                        // 端点公式未复原 ⇒ `from == to == center`（退化线段）。原版**照样**
                        // 调一次 `draw_line`（`0x4e1520` 的 2 个 `0x9bc228` 调用点），不跳过。
                        base.draw_line_ex(v2(*from), v2(*to), color_of(*color))
                            .width(*width)
                            .antialiased(*antialiased)
                            .done();
                    }
                    Primitive::Polygon { points, colors } => {
                        // `CanvasItem::draw_polygon` 要求 ≥3 个点，否则打印引擎错误
                        // ⇒ 顶点没复原时**不调**（文件头第 4 条）。
                        if points.len() < 3 || colors.is_empty() {
                            skipped += 1;
                            continue;
                        }
                        polygon += 1;
                        let mut pts = PackedVector2Array::new();
                        for p in points {
                            pts.push(v2(*p));
                        }
                        // 单个颜色 → 每个顶点一份（原版观测到「3 份同色」；份数 = 顶点数，
                        // 是**推断**，不硬编码 3）。见文件头对照表。
                        let mut cols = PackedColorArray::new();
                        for i in 0..points.len() {
                            let c = colors[i % colors.len()];
                            cols.push(color_of(c));
                        }
                        base.draw_polygon(&pts, &cols);
                    }
                }
            }
        }

        self.transform_total += transform;
        self.circle_total += circle;
        self.polygon_total += polygon;
        self.line_total += line;
        self.polygon_skipped += skipped;
    }
}

impl EffectDrawer {
    pub(crate) fn set_backend(&mut self, backend: &Rc<RefCell<GraphwarBackend>>) {
        if self.backend.is_some() {
            return;
        }
        self.backend = Some(Rc::downgrade(backend));
        // A pre-existing child may have received _ready before the plane mounted.
        if self.ready_calls != 0 {
            self.subscribe(&mut backend.borrow_mut());
        }
    }

    fn subscribe(&mut self, backend: &mut GraphwarBackend) {
        let mut info = self.to_gd();
        let mut tick = info.clone();
        self.runtime.subscribe(
            backend,
            move |id| info.bind_mut().on_effect_info_event(id),
            move || tick.bind_mut().on_tick_event(),
        );
    }

    /// Linux `0x4e2d50`。0x95fb50 的 FnMut 槽仅将 tag 44 的 +24 字段入队。
    fn on_effect_info_event(&mut self, effect_id: u32) {
        self.pending_effects.push(effect_id);
    }

    /// Linux `0x4e2a30`。使用上次 ready/process 缓存的 Rc。
    fn on_tick_event(&mut self) {
        if self.runtime.on_tick().is_some() {
            self.actual_tick_steps += 1;
        }
    }

    fn process_groups(&mut self) {
        if let Some(backend) = &self.backend {
            let backend = backend.upgrade();
            let backend = backend.as_ref().map(|b| b.borrow());
            let client = backend.as_ref().and_then(|b| b.client.as_ref());
            let mut rng = rand::thread_rng();
            self.runtime
                .process(&mut self.pending_effects, client, || rng.gen::<f64>());
            return;
        }
        let now = self.now_tick() as u32;
        self.runtime
            .groups
            .retain(|_, group| group.is_retained_at(now));
    }

    fn visible_data(&self, index: i64) -> Option<&Particle> {
        let index = usize::try_from(index).ok()?;
        let now = self.now_tick() as u32;
        self.effects
            .iter()
            .filter_map(|group| group.particles.first())
            .chain(
                self.scheduled
                    .iter()
                    .filter(|e| e.visible_at(now))
                    .map(|e| &e.data),
            )
            .nth(index)
    }
}

#[godot_api]
impl EffectDrawer {
    /// Adapter-only start notification, consumed without a GDScript timer queue.
    #[signal]
    fn effect_started(effect_id: i64);

    /// Explicit local preview entry. Network/replay groups originate from the
    /// typed EffectInfo manager notification, not a phase/lifetime mapping.
    #[func]
    fn spawn_group(&mut self, x: f64, y: f64, kind: i64) -> i64 {
        let Some(kind) = u8::try_from(kind).ok().and_then(EffectType::from_code) else {
            return -1;
        };
        let id = self.local_effect_id;
        self.local_effect_id = id.wrapping_sub(1);
        let tick = self.now_tick() as u32;
        let mut rng = rand::thread_rng();
        self.runtime.groups.insert(
            id,
            EffectGroup::new(Vec2D::new(x, y), kind, tick, || rng.gen::<f64>()),
        );
        self.base_mut().queue_redraw();
        i64::from(id)
    }

    #[func]
    fn group_ids(&self) -> PackedInt64Array {
        let mut ids = PackedInt64Array::new();
        for &id in self.runtime.groups.keys() {
            ids.push(i64::from(id));
        }
        ids
    }

    #[func]
    fn group_kind(&self, id: i64) -> i64 {
        let Ok(id) = u32::try_from(id) else { return -1 };
        let Some(group) = self.runtime.groups.get(&id) else {
            return -1;
        };
        // 诊断反查。原版 56 B 组不另存 kind，区分同为 64 个粒子的两组时
        // 同时考虑相位转换前后。
        let kind = match group.particles.first().map(|p| p.phase) {
            Some(Phase::Polygon | Phase::CircleSmall) => EffectType::Explosion,
            Some(Phase::CircleLargeA | Phase::CircleLargeB) => EffectType::Death,
            Some(Phase::LineA) => EffectType::Spark,
            Some(Phase::LineB | Phase::CircleDark) => EffectType::Ash,
            None => return -1,
        };
        i64::from(kind.code())
    }

    #[func]
    fn group_particle_count(&self, id: i64) -> i64 {
        u32::try_from(id)
            .ok()
            .and_then(|id| {
                self.runtime
                    .groups
                    .get(&id)
                    .map(|group| group.particles.len() as i64)
            })
            .unwrap_or(-1)
    }

    #[func]
    fn group_particle_state(&self, id: i64, index: i64) -> PackedFloat64Array {
        let mut out = PackedFloat64Array::new();
        let (Ok(id), Ok(index)) = (u32::try_from(id), usize::try_from(index)) else {
            return out;
        };
        let runtime = &self.runtime;
        if let Some(particle) = runtime
            .groups
            .get(&id)
            .and_then(|group| group.particles.get(index))
        {
            for value in [
                particle.pos.x,
                particle.pos.y,
                particle.vel.x,
                particle.vel.y,
                f64::from(particle.start_tick),
                f64::from(particle.duration_ticks),
                particle.phase as u8 as f64,
            ] {
                out.push(value);
            }
        }
        out
    }

    #[func]
    fn actual_particle_tick_steps(&self) -> i64 {
        self.actual_tick_steps
    }

    /// Authoritative sessions/replays read the installed shared counter. Legacy
    /// local/test spawn_effect callers retain their existing explicit clock API.
    #[func]
    fn use_shared_clock(&mut self, enabled: bool) {
        self.shared_clock = enabled;
        if enabled {
            if let Some(tick) = shared_integer_tick() {
                self.now_tick = tick;
            }
        }
    }

    /// 只用于诊断单粒子的绝对起始时刻和信号。
    #[func]
    fn receive_at(
        &mut self,
        effect_id: i64,
        x: f64,
        y: f64,
        phase: i64,
        duration_ticks: i64,
        start_tick: i64,
    ) -> i64 {
        let (Some(phase), Ok(start_tick), Ok(duration_ticks)) = (
            u8::try_from(phase).ok().and_then(Phase::from_byte),
            u32::try_from(start_tick),
            u32::try_from(duration_ticks),
        ) else {
            return -1;
        };
        self.scheduled.push(ScheduledEffect {
            id: effect_id,
            data: Particle::new(Vec2D::new(x, y), start_tick, duration_ticks, phase),
            announced: false,
        });
        self.base_mut().queue_redraw();
        self.scheduled.len() as i64
    }

    #[func]
    fn visible_effect_ids(&self) -> PackedInt64Array {
        let now = self.now_tick() as u32;
        let mut ids = PackedInt64Array::new();
        for effect in &self.scheduled {
            if effect.visible_at(now) {
                ids.push(effect.id);
            }
        }
        for &id in self.runtime.groups.keys() {
            ids.push(i64::from(id));
        }
        ids
    }

    #[func]
    fn scheduled_count(&self) -> i64 {
        (self.scheduled.len() + self.pending_effects.len()) as i64
    }

    /// 仅为诊断创建一个单粒子组。
    ///
    /// * `start_tick` 取**当前** tick（原版的起始 tick 从 tick 模块来，本类自己数）；
    /// * `phase` 取 `0..=6`（[`Phase::COUNT`]），越界返回 `-1` 且**不建**——原版跳表越界是
    ///   未定义行为，本类不猜分支。
    ///
    /// 返回建完之后 `effect_count()`。
    #[func]
    fn spawn_effect(&mut self, x: f64, y: f64, phase: i64, duration_ticks: i64) -> i64 {
        if !(0..=MAX_PHASE_BYTE).contains(&phase) {
            godot_warn!("EffectDrawer::spawn_effect 相位越界 {phase}（有效 0..=6）");
            return -1;
        }
        let Some(phase) = Phase::from_byte(phase as u8) else {
            return -1;
        };
        let duration_ticks = duration_ticks.clamp(0, u32::MAX as i64) as u32;
        let center = Vec2D::new(x, y);
        let particle = Particle::new(center, self.now_tick, duration_ticks, phase);
        self.effects.push(EffectGroup::single_particle(
            center,
            particle,
            self.now_tick,
            0,
            duration_ticks,
        ));
        self.base_mut().queue_redraw();
        self.effects.len() as i64
    }

    /// 按原版协议特效名生成统一粒子组，同时维护按种类统计的计数。
    #[func]
    pub fn spawn_named_effect(&mut self, kind: GString, x: f64, y: f64) -> i64 {
        let code = match kind.to_string().as_str() {
            "ExplosionEffect" => 0usize,
            "DeathEffect" => 1usize,
            "SparkEffect" => 2usize,
            "AshEffect" => 3usize,
            _ => return -1,
        };
        self.spawned_counts[code] += 1;
        self.spawn_group(x, y, code as i64)
    }

    /// 返回本局按种类累计的特效生成次数快照。
    #[func]
    pub fn spawned_counts(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        let total: i64 = self.spawned_counts.iter().sum();
        d.set("total", total);
        d.set("ExplosionEffect", self.spawned_counts[0]);
        d.set("DeathEffect", self.spawned_counts[1]);
        d.set("SparkEffect", self.spawned_counts[2]);
        d.set("AshEffect", self.spawned_counts[3]);
        d
    }

    /// 清空所有特效元素。
    #[func]
    pub fn clear_effects(&mut self) {
        self.effects.clear();
        self.scheduled.clear();
        self.runtime.groups.clear();
        self.pending_effects.clear();
        self.spawned_counts = [0; 4];
        self.base_mut().queue_redraw();
    }

    /// Drawable elements only; future authoritative births are scheduled, not visible.
    #[func]
    fn effect_count(&self) -> i64 {
        self.effects.len() as i64 + self.visible_effect_ids().len() as i64
    }

    /// 当前 tick（原版从模块 `+0x58` 读，本类自己数）。
    #[func]
    fn now_tick(&self) -> i64 {
        let now = if self.backend.is_some() {
            self.runtime.now()
        } else if self.shared_clock {
            shared_integer_tick()
        } else {
            None
        };
        i64::from(now.unwrap_or(self.now_tick))
    }

    /// 直接把当前 tick 设成某个值（验收脚本用它对齐期望值）。
    #[func]
    fn set_now_tick(&mut self, tick: i64) {
        self.now_tick = tick.clamp(0, u32::MAX as i64) as u32;
        self.base_mut().queue_redraw();
    }

    /// 单独实例化的绘制器允许手动步进。活体实例禁用按渲染帧补算。
    #[func]
    fn step(&mut self, delta_seconds: f64) -> i64 {
        if self.backend.is_some() || self.shared_clock {
            return self.now_tick();
        }
        self.now_tick = self
            .now_tick
            .saturating_add(effect_drawer::ticks_for_delta(delta_seconds));
        let now = self.now_tick;
        for group in &mut self.effects {
            effect_drawer::step_effects(&mut group.particles, now, delta_seconds, |_pos| false);
        }
        let obstacle = crate::_scaffold::root_wiring::kernel_bus()
            .and_then(|bus| bus.borrow().wiring().obstacle_manager());
        if let Some(obstacle) = obstacle {
            let obstacle = obstacle.borrow();
            for group in self.runtime.groups.values_mut() {
                group.step_effect(now, delta_seconds, |p| obstacle.is_obstacle([p.x, p.y]));
            }
        } else {
            for group in self.runtime.groups.values_mut() {
                group.step_effect(now, delta_seconds, |_| false);
            }
        }
        now as i64
    }

    /// 诊断单粒子逐个判活。活体组仅由 process 回收。
    #[func]
    fn retain_alive(&mut self) -> i64 {
        let now = self.now_tick() as u32;
        self.effects
            .retain(|g| g.particles.first().is_some_and(|p| p.is_alive_at(now)));
        self.scheduled.retain(|e| e.data.is_alive_at(now));
        if self.backend.is_none() {
            self.process_groups();
        }
        (self.effects.len() + self.scheduled.len() + self.runtime.groups.len()) as i64
    }

    /// 第 `index` 个元素现在的相位字节（越界返回 `-1`）。
    #[func]
    fn effect_phase(&self, index: i64) -> i64 {
        self.visible_data(index)
            .map(|e| e.phase as i64)
            .unwrap_or(-1)
    }

    /// 第 `index` 个元素此刻的透明度（走 [`effect_drawer::alpha_at`]；越界返回 `-1.0`）。
    ///
    /// 相位 6 是特例（固定 `ALPHA_PHASE6`），相位 1 走 `polygon_alpha` ⇒ 这两种情况
    /// 这里返回 `-1.0`，让调用方知道"这个相位不看 `alpha_at`"。
    #[func]
    fn effect_alpha(&self, index: i64) -> f64 {
        let Some(e) = self.visible_data(index) else {
            return -1.0;
        };
        match e.phase {
            Phase::CircleDark | Phase::Polygon => -1.0,
            _ => effect_drawer::alpha_at(self.now_tick() as u32, e.start_tick, e.duration_ticks)
                as f64,
        }
    }

    /// 给多边形相位一组**占位顶点**（棋盘坐标）。
    ///
    /// 原版的顶点公式**没复原**（`effect_drawer` 模块文档 §5：只读到两组点各乘 `0.2`）。
    /// 本类绝不发明几何 ⇒ 默认不画；调用方（验收脚本 / 未来的几何复原）给了点才画。
    /// 少于 3 个点等价于清空。
    #[func]
    fn set_polygon_placeholder(&mut self, points: PackedVector2Array) {
        self.polygon_placeholder = if points.len() < 3 {
            Vec::new()
        } else {
            points.as_slice().iter().map(|p| (p.x, p.y)).collect()
        };
        self.base_mut().queue_redraw();
    }

    /// 当前有几条占位顶点（0 = 不画多边形）。
    #[func]
    fn polygon_placeholder_count(&self) -> i64 {
        self.polygon_placeholder.len() as i64
    }

    /// `_draw` 被引擎调用过几次。
    #[func]
    fn draw_call_count(&self) -> i64 {
        self.draw_calls
    }

    /// `_process` 被引擎调用过几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.process_calls
    }

    /// `_ready` 被引擎调用过几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.ready_calls
    }

    /// 累计发出过几条 `draw_set_transform`。
    #[func]
    fn drawn_transform_total(&self) -> i64 {
        self.transform_total
    }

    /// 累计发出过几个 `draw_circle`。
    #[func]
    fn drawn_circle_total(&self) -> i64 {
        self.circle_total
    }

    /// 累计发出过几个 `draw_polygon`。
    #[func]
    fn drawn_polygon_total(&self) -> i64 {
        self.polygon_total
    }

    /// 累计发出过几条 `draw_line`。
    #[func]
    fn drawn_line_total(&self) -> i64 {
        self.line_total
    }

    /// 「本来要画多边形、但没有顶点」的次数。
    #[func]
    fn polygon_skipped_total(&self) -> i64 {
        self.polygon_skipped
    }
}

// ---------------------------------------------------------------------------
// 单测（**不碰引擎**：只钉住「本类用的是哪份常量/算式」，不发明第二份）
// ---------------------------------------------------------------------------
//
// 真正的验收在 `client/tools/draw_classes_check.gd`（headless，真引擎）。
// 这里钉的是三件容易悄悄跑偏的事：相位表、alpha 的分档、几何常量的来源。

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn authoritative_effect_gate_preserves_future_birth_and_inclusive_expiry() {
        let effect = ScheduledEffect {
            id: 70001,
            data: Particle::new(Vec2D::new(1.0, 2.0), 160, 33, Phase::CircleLargeA),
            announced: false,
        };
        assert!(!effect.visible_at(100));
        assert!(!effect.visible_at(159));
        assert!(effect.visible_at(160));
        assert!(effect.visible_at(193));
        assert!(!effect.visible_at(194));
        // The bridge preserves wire age; it does not feed this record through
        // the legacy phase stepper that changes start_tick by 600.
        assert_eq!(effect.data.start_tick, 160);
        assert_eq!(effect.data.phase, Phase::CircleLargeA);
        assert!((effect_drawer::alpha_at(171, effect.data.start_tick, 33) - 0.6).abs() < 1e-6);
    }

    /// 相位表就是 `effect_drawer::Phase` 的 7 个值，`MAX_PHASE_BYTE` 与它同步。
    #[test]
    fn phase_range_matches_the_pure_module() {
        assert_eq!(Phase::COUNT, 7);
        assert_eq!(MAX_PHASE_BYTE, 6);
        for b in 0..=MAX_PHASE_BYTE as u8 {
            assert!(Phase::from_byte(b).is_some(), "相位 {b} 应该有效");
        }
        assert!(Phase::from_byte(7).is_none(), "相位 7 在跳表外");
        assert!(Phase::from_byte(255).is_none());
    }

    /// 半径只有 0.05 / 0.06 两个值，且**圆相位**才有半径（多边形 / 线段没有）。
    #[test]
    fn circle_radii_come_from_the_two_constants() {
        assert_eq!(
            Phase::CircleSmall.circle_radius(),
            Some(effect_drawer::RADIUS_SMALL)
        );
        for p in [Phase::CircleLargeA, Phase::CircleLargeB, Phase::CircleDark] {
            assert_eq!(p.circle_radius(), Some(effect_drawer::RADIUS_LARGE));
        }
        for p in [Phase::Polygon, Phase::LineA, Phase::LineB] {
            assert_eq!(p.circle_radius(), None);
        }
        assert!((effect_drawer::RADIUS_SMALL - 0.05).abs() < 1e-9);
        assert!((effect_drawer::RADIUS_LARGE - 0.06).abs() < 1e-9);
    }

    /// `_draw` 真的是「1 条变换 + 每个存活元素 1 条图元」，而且相位 0 给的是圆。
    ///
    /// 这是验收脚本里「circle_total == 1」那条断言在 Rust 侧的对应物。
    #[test]
    fn frame_primitives_is_one_transform_plus_one_per_effect() {
        let e = Particle::new(Vec2D::new(5.0, 5.0), 0, 60, Phase::CircleSmall);
        let prims = effect_drawer::frame_primitives(&[e], 0, false, (500.0, 300.0));
        assert_eq!(prims.len(), 2, "1 条 SetTransform + 1 条图元");
        assert!(matches!(prims[0], Primitive::SetTransform(_)));
        let Primitive::Circle { center, radius, color, .. } = prims[1] else {
            panic!("相位 0 应该是圆，实际 {:?}", prims[1]);
        };
        assert_eq!(center, (5.0, 5.0));
        assert_eq!(radius, effect_drawer::RADIUS_SMALL);
        // `alpha_at(0, 0, 60)` = 0.9（`now <= start` 那条快路）
        assert!((color.a - 0.9).abs() < 1e-6, "a={}", color.a);
    }

    /// 过期元素不再进图元清单（`is_alive_at` = `now <= start + duration`）。
    #[test]
    fn expired_effects_do_not_emit_primitives() {
        let e = Particle::new(Vec2D::new(0.0, 0.0), 0, 10, Phase::CircleSmall);
        assert!(!effect_drawer::frame_primitives(&[e], 11, false, (500.0, 300.0))
            .iter()
            .any(|p| matches!(p, Primitive::Circle { .. })));
        assert!(effect_drawer::frame_primitives(&[e], 10, false, (500.0, 300.0))
            .iter()
            .any(|p| matches!(p, Primitive::Circle { .. })));
    }

    /// 多边形相位在纯逻辑里**故意没有顶点**（本类据此记 `polygon_skipped`）。
    #[test]
    fn polygon_phase_has_no_vertices_to_draw() {
        let e = Particle::new(Vec2D::new(5.0, 5.0), 0, 60, Phase::Polygon);
        let prims = effect_drawer::frame_primitives(&[e], 0, false, (500.0, 300.0));
        let Primitive::Polygon { points, colors } = &prims[1] else {
            panic!("相位 1 应该是多边形，实际 {:?}", prims[1]);
        };
        assert!(points.is_empty(), "顶点公式未复原 ⇒ 故意留空");
        assert_eq!(colors.len(), 1, "纯逻辑给 1 个颜色，本类按顶点数复制");
    }

    /// 线段相位给的是**退化**线段（`from == to == center`）—— 原版端点未复原。
    #[test]
    fn line_phase_is_a_degenerate_segment() {
        let e = Particle::new(Vec2D::new(3.0, -4.0), 0, 60, Phase::LineA);
        let prims = effect_drawer::frame_primitives(&[e], 0, false, (500.0, 300.0));
        let Primitive::Line { from, to, .. } = &prims[1] else {
            panic!("相位 4 应该是线段，实际 {:?}", prims[1]);
        };
        assert_eq!(from, to, "端点公式未复原 ⇒ 两端同点");
        assert_eq!(*from, (3.0, -4.0));
    }

    /// `ticks_for_delta`：60 tick = 1 秒，1/60 s 一帧 = 1 tick（`60 × 0.016666…` 截断后是 0 还是 1，
    /// 由纯逻辑决定，别在这里"修"它）。
    #[test]
    fn step_advances_ticks_by_the_pure_rule() {
        assert_eq!(effect_drawer::ticks_for_delta(1.0), 60);
        assert_eq!(effect_drawer::ticks_for_delta(0.5), 30);
        assert_eq!(effect_drawer::ticks_for_delta(-1.0), 0, "负数夹到 0");
        // ⚠️ `60.0 × (1.0/60.0)` 在 f64 里**不是**精确的 1（实测截断后得 **1**），所以
        // "一帧 = 几 tick"由浮点舍入决定，靠整除猜会错。这里只钉住它落在 `0..=1` 里。
        let per_frame = effect_drawer::ticks_for_delta(1.0 / 60.0);
        assert!(per_frame <= 1, "per_frame={per_frame}");
        // 1/600 s（物理子步）比一帧还小一个数量级 ⇒ 60·(1/600) = 0.1 ⇒ 截断成 0。
        assert_eq!(
            effect_drawer::ticks_for_delta(effect_drawer::FIXED_STEP_SECONDS),
            0
        );
    }
}
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;

#[cfg(test)]
mod denom_step_effect_tests {
    //! T108：`EffectDrawer::step_effect`（linux `0x4eb450` / arm64 `0x444d2c`）的边界与分支。
    //!
    //! 期望值来源 = **反汇编读出的立即数/分支**（不是"我方输出"）：
    //!  * `0x4eb4c2 add edx,0x258` ⇒ 相位推进 **600** tick
    //!  * `0x4eb4bb mov ecx,0x5b` + `bt ecx,edx` ⇒ 终态相位 = 位图 `0x5b` = `{0,1,3,4,6}`
    //!  * `0x4eb4e7 cmp edx,2` + `0x4eb4f6 mov byte [..],3` ⇒ 相位 **2 → 3**
    //!  * `0x4eb507 mov byte [..],6` ⇒ 其余可推进相位 **→ 6**
    //!  * `0x19f918` = `60.0`（`mulsd` @ `0x4eb481`）、`0x19ed20`/`0x19f9f0` = `1/600`（`mulpd` @ `0x4eb56f`）
    use super::*;

    fn group_with(phase: Phase, start_tick: u32, source_start_tick: u32) -> EffectGroup {
        let mut p = Particle::new(Vec2D::new(1.0, 2.0), start_tick, 600, phase);
        p.vel = Vec2D::new(60.0, 0.0);
        EffectGroup::single_particle(Vec2D::new(1.0, 2.0), p, source_start_tick, 0, 600)
    }

    #[test]
    fn phase_advance_is_600_ticks_and_only_for_non_terminal_phases() {
        // 常量本身就是证据：0x258 / 0x5b / 60.0 / 1/600
        assert_eq!(PHASE_TICKS, 0x258, "相位推进量应为 0x258");
        assert_eq!(STATE_TERMINAL_MASK, 0x5b, "终态位图应为 0x5b");
        assert_eq!(TICKS_PER_SECOND, 60.0);
        // 位图 0x5b = 0b1011011 ⇒ 终态 {0,1,3,4,6}、可推进 {2,5}
        for p in [Phase::CircleSmall, Phase::Polygon, Phase::CircleLargeB, Phase::LineA, Phase::CircleDark] {
            assert!(p.is_terminal(), "{p:?} 应被 `bt 0x5b` 判成终态");
        }
        for p in [Phase::CircleLargeA, Phase::LineB] {
            assert!(!p.is_terminal(), "{p:?} 应可推进");
        }

        // 相位 2 → 3（`cmp edx,2` / `mov byte ..,3`），start_tick += 600
        let mut fx = EffectDrawerCore::new();
        fx.effects.insert(1, group_with(Phase::CircleLargeA, 0, 0));
        fx.step_effect(600, 0.0, |_| false); // delta=0 ⇒ 快路径：只推进相位
        assert_eq!(fx.effects[&1].particles[0].phase, Phase::CircleLargeB);
        assert_eq!(fx.effects[&1].particles[0].start_tick, 600, "`add eax,0x258` 的 600");

        // 相位 5 → 6（`_ => 6` 那一臂）
        let mut fx2 = EffectDrawerCore::new();
        fx2.effects.insert(1, group_with(Phase::LineB, 0, 0));
        fx2.step_effect(600, 0.0, |_| false);
        assert_eq!(fx2.effects[&1].particles[0].phase, Phase::CircleDark);
        assert_eq!(fx2.effects[&1].particles[0].start_tick, 600);

        // 终态相位一律不动（`bt` + `jb` 跳过）
        let mut fx3 = EffectDrawerCore::new();
        fx3.effects.insert(1, group_with(Phase::CircleSmall, 0, 0));
        fx3.step_effect(600, 0.0, |_| false);
        assert_eq!(fx3.effects[&1].particles[0].phase, Phase::CircleSmall);
        assert_eq!(fx3.effects[&1].particles[0].start_tick, 0);

        // `start_tick > elapsed` 不推进（`0x4eb4f0 cmp edx,[rsp+4]` + `ja`）
        let mut fx4 = EffectDrawerCore::new();
        fx4.effects.insert(1, group_with(Phase::CircleLargeA, 1000, 0));
        fx4.step_effect(600, 0.0, |_| false);
        assert_eq!(fx4.effects[&1].particles[0].phase, Phase::CircleLargeA);
    }

    #[test]
    fn integration_is_ten_fixed_substeps_per_sixtieth() {
        // `delta = 1/60 s`、子步 `1/600 s` ⇒ **10 步**；每步 `pos += vel × (1/600)`
        // ⇒ `vel.x = 60` 时一步 0.1、十步 1.0（浮点累加，允许 1 ulp 量级误差）
        let mut fx = EffectDrawerCore::new();
        fx.effects.insert(1, group_with(Phase::CircleSmall, 0, 0));
        fx.step_effect(1, TICK_DELTA_SECONDS, |_| false);
        // 初值 pos.x = 1.0 ⇒ 十步之后应是 2.0（位移 1.0）
        assert!(
            (fx.effects[&1].particles[0].pos.x - 2.0).abs() < 1e-15,
            "十步 60×(1/600) 应位移 1.0（1.0 → 2.0），实际 {}",
            fx.effects[&1].particles[0].pos.x
        );
        assert_eq!(fx.effects[&1].particles[0].pos.y, 2.0, "vel.y = 0 ⇒ y 不动");

        // `delta = 0` ⇒ 快路径，**不积分**（`0x4eb4b3 ucomisd/ja`：只有 >0 才进慢路径）
        let mut fx2 = EffectDrawerCore::new();
        fx2.effects.insert(1, group_with(Phase::CircleSmall, 0, 0));
        fx2.step_effect(1, 0.0, |_| false);
        assert_eq!(fx2.effects[&1].particles[0].pos, Vec2D::new(1.0, 2.0), "delta=0 不应移动");

        // 撞障碍 ⇒ 速度清零（仅在 source_start_tick < now_tick 时启用碰撞分支）
        let mut fx3 = EffectDrawerCore::new();
        fx3.effects.insert(1, group_with(Phase::CircleSmall, 0, 0));
        fx3.step_effect(1, TICK_DELTA_SECONDS, |p| p.x >= 1.05);
        assert_eq!(fx3.effects[&1].particles[0].vel, Vec2D::ZERO, "撞障碍后速度必须清零");
        assert!(fx3.effects[&1].particles[0].pos.x > 1.0 && fx3.effects[&1].particles[0].pos.x <= 1.1 + 1e-15);
    }

    /// 空元素表：`0x4eb462 test rax,rax; je 0x4eb81c`（len==0 直接返回）。
    #[test]
    fn empty_effect_table_returns_early() {
        let mut fx = EffectDrawerCore::new();
        fx.step_effect(12345, TICK_DELTA_SECONDS, |_| {
            panic!("len=0 时不该调障碍判定（`0x4eb462 je 0x4eb81c`）")
        });
        assert!(fx.effects.is_empty());
    }
}

// ---------------------------------------------------------------------------
// 以下两段并自 `src/effect_drawer/particles.rs` 与 `src/effect_drawer/runtime.rs`（PR #1）。
// 内联模块而不是独立文件：原版该模块是单文件，见文件顶部说明。
// ---------------------------------------------------------------------------

/// Windows `effect_drawer` 的粒子组语义（并自 `src/effect_drawer/particles.rs`）。
pub mod particles {
//! Linux `0x4ea690` / Windows `0xc7400` 的 56 字节组和 48 字节粒子。
//! 对照保留平台的三角函数入口。种子、组的遍历顺序和未读尾字节未知。

use super::{Color, Phase, Primitive, Vec2D};
use crate::{_scaffold::windows_math, graphwar_effect_manager::EffectType};

/// Windows tick caller RVA 0xbfe0b; substep constant RVA 0x14d4620.
pub const TICK_DELTA_SECONDS: f64 = 0.016_666_666_666_666_666;
pub const FIXED_STEP_SECONDS: f64 = 0.001_666_666_666_666_666_8;

/// Defined fields of a stride-48 particle; trailing bytes have no established name.
#[derive(Clone, Copy, Debug, PartialEq)]
#[repr(C)]
pub struct Particle {
    pub pos: Vec2D,
    pub vel: Vec2D,
    /// T: motion cutoff/transition tick and draw reference, not a birth gate.
    pub start_tick: u32,
    /// D: draw duration only; step never reads this field.
    pub duration_ticks: u32,
    pub phase: Phase,
}

impl Particle {
    /// 构造单个粒子（初速度为零）。
    pub fn new(pos: Vec2D, start_tick: u32, duration_ticks: u32, phase: Phase) -> Self {
        Self {
            pos,
            vel: Vec2D::ZERO,
            start_tick,
            duration_ticks,
            phase,
        }
    }

    /// All seven draw branches use an unsigned, wrapped absolute deadline.
    pub fn is_alive_at(&self, now_tick: u32) -> bool {
        self.start_tick.wrapping_add(self.duration_ticks) >= now_tick
    }

    /// 归一化绘制进度 `(now - start) / duration`，截到 `[0, 1]`；`duration == 0` 返回 `1.0`。
    pub fn progress(&self, now_tick: u32) -> f32 {
        if self.duration_ticks == 0 {
            return 1.0;
        }
        let elapsed = now_tick.saturating_sub(self.start_tick) as f32;
        (elapsed / self.duration_ticks as f32).clamp(0.0, 1.0)
    }

    fn transition(&mut self) {
        self.phase = match self.phase {
            Phase::CircleLargeA => Phase::CircleLargeB,
            Phase::LineB => Phase::CircleDark,
            _ => return,
        };
        self.start_tick = self.start_tick.wrapping_add(600);
    }

    fn has_motion_cutoff(&self) -> bool {
        matches!(self.phase, Phase::Polygon | Phase::CircleLargeA | Phase::LineB)
    }
}

/// Original group fields, retaining raw names where independent meanings are unknown.
#[derive(Clone, Debug, PartialEq)]
#[repr(C)]
pub struct EffectData {
    pub particles: Vec<Particle>,
    pub center: Vec2D,
    pub source_start_tick: u32,
    pub raw_group_2c: u32,
    pub raw_group_30: u32,
}

pub use EffectData as EffectGroup;

impl EffectData {
    /// 原版粒子组（`EffectData`）结构体字节数（Linux / Android arm64 / Windows 一致）。
    pub const GROUP_SIZE_BYTES: usize = 56;
    /// 原版粒子元素步长（字节）。
    pub const PARTICLE_STRIDE_BYTES: usize = 48;

    /// 构造仅包含单个粒子的粒子组（供单粒子诊断入口与单元测试使用）。
    pub fn single_particle(
        center: Vec2D,
        particle: Particle,
        source_start_tick: u32,
        fade_start_delay: u32,
        fade_duration: u32,
    ) -> Self {
        Self {
            particles: vec![particle],
            center,
            source_start_tick,
            raw_group_2c: fade_start_delay,
            raw_group_30: fade_duration,
        }
    }

    /// 组级延迟 tick（原版结构体第 4 个字段，参与 `process` 过期回收）。
    pub fn fade_start_delay(&self) -> u32 {
        self.raw_group_2c
    }

    /// 组级淡出持续 tick（原版结构体第 5 个字段，参与 `process` 过期回收）。
    pub fn fade_duration(&self) -> u32 {
        self.raw_group_30
    }

    /// Linux `0x4ea690`。每粒子从同一 RNG 取 2、3 或 4 个 Standard<f64>。
    pub fn new(
        center: Vec2D,
        kind: EffectType,
        source_start_tick: u32,
        uniform: impl FnMut() -> f64,
    ) -> Self {
        #[cfg(target_os = "windows")]
        return Self::new_windows(center, kind, source_start_tick, uniform);
        #[cfg(not(target_os = "windows"))]
        Self::construct(center, kind, source_start_tick, uniform, f64::sin_cos)
    }

    /// Windows `0xc7400` 使用的两次独立调用，保留原 DLL 取整。
    pub fn new_windows(
        center: Vec2D,
        kind: EffectType,
        source_start_tick: u32,
        uniform: impl FnMut() -> f64,
    ) -> Self {
        Self::construct(center, kind, source_start_tick, uniform, |theta| {
            (windows_math::sin(theta), windows_math::cos(theta))
        })
    }

    fn construct(
        center: Vec2D,
        kind: EffectType,
        source_start_tick: u32,
        mut uniform: impl FnMut() -> f64,
        sin_cos: impl Fn(f64) -> (f64, f64),
    ) -> Self {
        let (count, delay, duration, raw_group_2c, raw_group_30) = match kind {
            EffectType::Explosion => (80, 10, 15, 10, 15),
            EffectType::Death | EffectType::Ash => (64, 8, 60, 610, 60),
            EffectType::Spark => (96, 20, 30, 15, 30),
        };
        let mut particles = Vec::new();
        for index in 0..count {
            let angle_draw = uniform();
            let theta = (angle_draw + angle_draw) * core::f64::consts::PI;
            let speed_draw = uniform();
            let (speed, phase) = match kind {
                EffectType::Explosion if index < 64 => (speed_draw * 7.5, Phase::Polygon),
                EffectType::Explosion => (speed_draw * 3.0, Phase::CircleSmall),
                EffectType::Death | EffectType::Ash => {
                    let summed = speed_draw + uniform();
                    let averaged = summed * 0.5;
                    let scaled = averaged * 5.0;
                    (
                        scaled + 1.0,
                        if kind == EffectType::Death {
                            Phase::CircleLargeA
                        } else {
                            Phase::LineB
                        },
                    )
                }
                EffectType::Spark => {
                    let doubled = speed_draw + speed_draw;
                    (doubled + 2.0, Phase::LineA)
                }
            };
            let (sin, cos) = sin_cos(theta);
            let vel = Vec2D::new(sin * speed, cos * speed);
            let pos = if kind == EffectType::Spark {
                let x = jitter(uniform());
                let y = jitter(uniform());
                Vec2D::new(x + center.x, y + center.y)
            } else {
                center
            };
            particles.push(Particle {
                pos,
                vel,
                start_tick: source_start_tick.wrapping_add(delay),
                duration_ticks: duration,
                phase,
            });
        }
        Self {
            particles,
            center,
            source_start_tick,
            raw_group_2c,
            raw_group_30,
        }
    }

    /// Linux 0x444200 / Windows 0xf81ac. Equality removes a nonempty group.
    /// The caller applies the original provider+0x40 process gate separately.
    pub fn is_retained_at(&self, now_tick: u32) -> bool {
        self.raw_group_2c
            .wrapping_add(self.source_start_tick)
            .wrapping_add(self.raw_group_30)
            > now_tick
    }

    /// Linux 0x4eb450 / Windows 0xc7f80. Obstacle queries occur AFTER each full h move
    /// only when source S<now; a hit clears V to +0 and keeps the advanced P.
    pub fn step_effect(
        &mut self,
        now_tick: u32,
        delta_seconds: f64,
        mut is_obstacle: impl FnMut(Vec2D) -> bool,
    ) {
        if self.particles.is_empty() {
            return;
        }
        // Rust's saturating float cast matches the recorded clamp/truncate values,
        // including NaN -> 0 (the x86 invalid sentinel's low 32 bits).
        let before = now_tick.saturating_sub((60.0 * delta_seconds) as u32);
        let collision_path = self.source_start_tick < now_tick;
        for p in &mut self.particles {
            if !(delta_seconds > 0.0) {
                if p.start_tick <= before {
                    p.transition();
                }
                continue;
            }
            if matches!(p.phase, Phase::CircleLargeB | Phase::CircleDark) {
                continue;
            }
            if p.has_motion_cutoff() && p.start_tick <= before {
                p.transition();
                continue;
            }
            let free_step = p.vel.scale(FIXED_STEP_SECONDS);
            let mut acc = 0.0;
            loop {
                if collision_path {
                    p.pos = p.vel.scale(FIXED_STEP_SECONDS).add(p.pos);
                    if is_obstacle(p.pos) {
                        p.vel = Vec2D::ZERO;
                    }
                } else {
                    p.pos = p.pos.add(free_step);
                }
                acc += FIXED_STEP_SECONDS;
                let remaining_ticks = ((delta_seconds - acc) * 60.0) as u32;
                let at = now_tick.saturating_sub(remaining_ticks);
                if p.has_motion_cutoff() && p.start_tick <= at {
                    p.transition();
                    break;
                }
                if !(delta_seconds > acc) {
                    break;
                }
            }
        }
    }

    /// Particle append order only; the caller supplies the HashMap group order
    /// and the single draw transform. No separate center-flash exists in this draw.
    pub fn primitives(&self, now_tick: u32) -> Vec<Primitive> {
        self.particles
            .iter()
            .filter_map(|p| self.particle_primitive(p, now_tick))
            .collect()
    }

    pub fn particle_primitive(&self, p: &Particle, now_tick: u32) -> Option<Primitive> {
        if !p.is_alive_at(now_tick) {
            return None;
        }
        let position = narrow(p.pos);
        let primitive = match p.phase {
            Phase::Polygon => {
                // RVAs 0xbe9e9..0xbeacc: the base is at GROUP center C.
                let dx = p.pos.x - self.center.x;
                let dy = p.pos.y - self.center.y;
                let left = normalise(Vec2D::new(sign_flip(dy), dx)).scale(0.2);
                let right = normalise(Vec2D::new(dy, sign_flip(dx))).scale(0.2);
                let a = fade(p, now_tick, 0.9);
                Primitive::Polygon {
                    points: vec![
                        position,
                        narrow(left.add(self.center)),
                        narrow(self.center.add(right)),
                    ],
                    colors: vec![
                        Color::new(1.0, 0.8, 0.0, a),
                        Color::new(1.0, 0.3, 0.0, a),
                        Color::new(1.0, 0.3, 0.0, a),
                    ],
                }
            }
            Phase::LineA | Phase::LineB => {
                let dx = p.pos.x - self.center.x;
                let dy = p.pos.y - self.center.y;
                let xx = dx * dx;
                let yy = dy * dy;
                let distance2 = yy + xx;
                let a = if distance2 > f64::from_bits(0x3ff0_0000_1000_0000) {
                    maxss_zero(2.0 - distance2 as f32)
                } else {
                    1.0
                };
                let offset = normalise(p.vel).scale(0.2);
                Primitive::Line {
                    from: position,
                    to: narrow(offset.add(p.pos)),
                    color: Color::new(0.9, 0.6, 0.1, a),
                    width: -1.0,
                    antialiased: false,
                }
            }
            phase => {
                // Windows RVAs 0xbe8c0/0xbed80/0xbee50/0xbf180; constants
                // 0x14d4400=(.6,.2), 0x14d4360=.7, 0x14d4370=(.1,.1).
                // MOVSS XMM10,[.7] at 0xbe7fa clears its green lane to zero.
                // Phase6 also fades with gain .7, rather than constant alpha.
                let (radius, rgb, gain) = match phase {
                    Phase::CircleSmall => (0.05, (0.6, 0.2, 0.1), 0.9),
                    Phase::CircleLargeA | Phase::CircleLargeB => (0.06, (0.7, 0.0, 0.0), 0.7),
                    Phase::CircleDark => (0.06, (0.1, 0.1, 0.1), 0.7),
                    _ => unreachable!(),
                };
                Primitive::Circle {
                    center: position,
                    radius,
                    color: Color::new(rgb.0, rgb.1, rgb.2, fade(p, now_tick, gain)),
                    filled: true,
                    width: -1.0,
                    antialiased: false,
                }
            }
        };
        Some(primitive)
    }
}

fn jitter(draw: f64) -> f64 {
    let centered = draw + (-0.5);
    let doubled = centered + centered;
    let half = doubled * 0.5;
    half * 0.5
}

fn narrow(p: Vec2D) -> (f32, f32) {
    (p.x as f32, p.y as f32)
}
fn sign_flip(value: f64) -> f64 {
    f64::from_bits(value.to_bits() ^ (1 << 63))
}
fn maxss_zero(value: f32) -> f32 {
    if value > 0.0 {
        value
    } else {
        0.0
    }
}

fn fade(p: &Particle, now: u32, gain: f32) -> f32 {
    if now <= p.start_tick {
        return gain;
    }
    let fraction = (now - p.start_tick) as f32 / p.duration_ticks as f32;
    let remaining = 1.0 - fraction;
    maxss_zero(remaining * gain)
}

/// Original Vector2D<f64>::normalise RVA 0x624d00. Keep zero/subnormal
/// input bits when squared length underflows, and narrow only AFTER geometry.
fn normalise(v: Vec2D) -> Vec2D {
    let xx = v.x * v.x;
    let yy = v.y * v.y;
    let q = yy + xx;
    let magnitude = q.sqrt();
    let divided = Vec2D::new(v.x / magnitude, v.y / magnitude);
    if q == 0.0 {
        v
    } else {
        divided
    }
}

}

pub mod runtime {
    //! Linux EffectDrawer 的 HashMap 与两个模块缓存。Vec<u32> 位于 Base 之前，
    //! 修饰节点的 Godot 句柄不参与客户端持有的模块借用。
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::rc::Rc;

    use super::{EffectData, Vec2D, SUBSCRIBED_EVENTS, TICKS_PER_SECOND, TICK_DELTA_SECONDS};
    use crate::graphwar_backend::GraphwarBackend;
    use crate::graphwar_effect_manager::GraphwarEffectManager;
    use crate::graphwar_event_queue::QueuedEvent;
    use crate::graphwar_game_client::GraphwarGameClient;
    use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
    use crate::graphwar_tick_handler::GraphwarTickHandler;

    #[derive(Default)]
    #[repr(C)]
    pub struct EffectRuntime {
        pub groups: HashMap<u32, EffectData>,
        pub obstacles: Option<Rc<RefCell<GraphwarObstacleManager>>>,
        pub clock: Option<Rc<RefCell<GraphwarTickHandler>>>,
    }

    impl EffectRuntime {
        // 0x4e25b0 / 0x4e2f80 取同一对 Rc。无客户端时不改缓存。
        fn refresh(&mut self, client: &GraphwarGameClient) {
            let modules = client.modules.borrow();
            self.obstacles = Some(modules.get_module().unwrap());
            self.clock = Some(modules.get_module().unwrap());
        }

        /// 0x4e281b / 0x4e28ac。两个回调仅访问捕获的绘制器，
        /// 派发期间 Backend 和 Client 都可能已被独占借用。
        pub fn subscribe(
            &mut self,
            backend: &mut GraphwarBackend,
            mut info: impl FnMut(u32) + 'static,
            mut tick: impl FnMut() + 'static,
        ) {
            if let Some(client) = &backend.client {
                self.refresh(client);
            }
            backend.subscribe_to_event(SUBSCRIBED_EVENTS[0], move |event| {
                let QueuedEvent::EffectInfo { effect_id, .. } = event else {
                    panic!()
                };
                info(*effect_id);
            });
            backend.subscribe_to_event(SUBSCRIBED_EVENTS[1], move |_| tick());
        }

        pub fn now(&self) -> Option<u32> {
            self.clock.as_ref().map(|t| t.borrow().current_tick())
        }

        /// 0x4e2a30。时间取缓存时钟，忽略事件载荷与暂停位。
        /// 返回执行的组步数供对拍，None 表示尚未缓存两个模块。
        pub fn on_tick(&mut self) -> Option<usize> {
            let obstacles = self.obstacles.as_ref()?.borrow();
            let now = self.now()?;
            for group in self.groups.values_mut() {
                group.step_effect(now, TICK_DELTA_SECONDS, |p| {
                    obstacles.is_obstacle([p.x, p.y])
                });
            }
            Some(self.groups.len())
        }

        /// 0x4e2f80。消费就绪 ID，返回实际构造次数（包含同 ID 覆盖）。
        pub fn process(
            &mut self,
            pending: &mut Vec<u32>,
            client: Option<&GraphwarGameClient>,
            uniform: impl FnMut() -> f64,
        ) -> usize {
            let Some(client) = client else {
                self.groups.clear();
                return 0;
            };
            self.refresh(client);
            let manager = client
                .modules
                .borrow()
                .get_module::<GraphwarEffectManager>()
                .unwrap();
            let effects = manager.borrow();
            let clock = self.clock.as_ref().unwrap().borrow();
            let obstacles = self.obstacles.as_ref().unwrap().borrow();
            process_groups(
                pending,
                &mut self.groups,
                &effects,
                &obstacles,
                &clock,
                uniform,
            )
        }
    }

    pub(super) fn process_groups(
        pending: &mut Vec<u32>,
        groups: &mut HashMap<u32, EffectData>,
        manager: &GraphwarEffectManager,
        obstacles: &GraphwarObstacleManager,
        clock: &GraphwarTickHandler,
        mut uniform: impl FnMut() -> f64,
    ) -> usize {
        let now = clock.current_tick();
        let queued = pending.len();
        // 0x3cb080 保留找不到记录或尚未到期的 ID。同 ID 再次查询最新记录，
        // 包括同一帧内的重复 ID，构造与快进均发生在插入和覆盖旧组之前。
        pending.retain(|&id| {
            let Some(info) = manager.get(id) else {
                return true;
            };
            if now < info.start_tick {
                return true;
            }
            let mut group = EffectData::new(
                Vec2D::new(info.pos_x, info.pos_y),
                info.effect_type,
                info.start_tick,
                &mut uniform,
            );
            let elapsed = f64::from(now - info.start_tick) / TICKS_PER_SECOND;
            group.step_effect(now, elapsed, |p| obstacles.is_obstacle([p.x, p.y]));
            groups.insert(id, group);
            false
        });
        // 0x4e346f → 0x444200。暂停只抑制这一次组级回收。
        if !clock.is_paused() {
            groups.retain(|_, group| group.is_retained_at(now));
        }
        queued - pending.len()
    }
}

#[cfg(all(test, target_pointer_width = "64"))]
mod layout_tests {
    use super::{particles::*, runtime::EffectRuntime};
    use std::mem::{offset_of, size_of};

    #[test]
    fn linux_particle_group_and_module_cache_layout() {
        assert_eq!(size_of::<Particle>(), 48);
        assert_eq!(
            [
                offset_of!(Particle, pos),
                offset_of!(Particle, vel),
                offset_of!(Particle, start_tick),
                offset_of!(Particle, duration_ticks),
                offset_of!(Particle, phase)
            ],
            [0, 16, 32, 36, 40]
        );
        assert_eq!(size_of::<EffectData>(), 56);
        assert_eq!(
            [
                offset_of!(EffectData, particles),
                offset_of!(EffectData, center),
                offset_of!(EffectData, source_start_tick),
                offset_of!(EffectData, raw_group_2c),
                offset_of!(EffectData, raw_group_30)
            ],
            [0, 24, 40, 44, 48]
        );
        assert_eq!(size_of::<EffectRuntime>(), 64);
        assert_eq!(
            [
                offset_of!(EffectRuntime, groups),
                offset_of!(EffectRuntime, obstacles),
                offset_of!(EffectRuntime, clock)
            ],
            [0, 48, 56]
        );
    }
}
