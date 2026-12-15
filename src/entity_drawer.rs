//! `entity_drawer.rs` — 原版棋盘实体绘制（Rust 侧）的复原。
//!
//! **范围**：本模块的 **10 个有源级名字的函数**全部落地址并解算术（§2 起）；
//! §1 是其中的 `draw` = **vaddr `0x4b2890`**（Ghidra `0x5b2890`），
//! 函数体 `0x4b2890..=0x4b3fea`（`0x4b3feb` 起是 `int3` 填充；`0x4b3ff0` 是 `IControl::init`）。
//!
//! 纯布局函数与 GDExtension 控制器共用计算。`tools/entity_ring_oracle.py`、
//! `tools/entity_layout_oracle.py` 从 Linux ELF 取图元、属性与标签生命周期。
//!
//! # 它画什么（证据档位见每一条）
//!
//! `EntityDrawer::draw` 的绘制原语只有两类：
//!
//! | 原语 | 包装函数 | GOT 槽 | 调用点 | 档位 |
//! |---|---|---|---|---|
//! | `draw_arc` ×3 | `0x8abca0` | `0x9bc020` | `0x4b366c` `0x4b36fd` `0x4b378a` | **观测** |
//! | `draw_polygon` ×3（经 `0x4b9a70`） | — | — | `0x4b30b7` `0x4b30e8` `0x4b3119` | **观测** |
//!
//! ⚠️ 定位这些原语**必须**走 GOT 槽 + `.rela.dyn`：包装函数没有 `call rel32` 调用者，
//! 只看直接调用会得出"原版什么都不画"的错误结论。
//!
//! # 士兵/靶子**不在** `draw` 里（本轮补全，见 §2.2 与 `docs/16-client.md` §21）
//!
//! `draw` 里 `draw_texture_rect` 与 `draw_line` 的调用点数都是 **0**
//! （同一张 GOT 表全量扫过）——这是对的，但**不代表**"士兵由别的函数用 `draw_*` 画"。
//! 实际情况是：`EntityDrawer` 有一棵**子节点树**，
//!
//! * 皮肤 / 脸 / 帽子 = 3 个 `Sprite2D`（贴图来自 `GraphwarTextureLoader`），
//! * 士兵所属玩家有名字时才建 `RichTextLabel`（`res://name_label.tscn`）。
//!
//! 三层精灵和标签分四张表缓存。阵亡当帧隐藏精灵，已有名字的士兵仍淡出 60 tick。
//! `draw` 先发三段弧，本机的人类玩家再发三个箭头。

/// 圆周率，仅用于把二进制里的弧度临界值表达成人能读的角度。
pub const PI: f64 = std::f64::consts::PI;

// ---------------------------------------------------------------------------
// 常量表：每一个都指明 `.rodata` 地址与在指令里的用法，方便复核
// ---------------------------------------------------------------------------

/// 每段弧的折点数。`mov $0xa,%esi` @ `0x4b3655` / `0x4b36e6` / `0x4b3773`。**观测**
pub const ARC_POINT_COUNT: u32 = 10;

/// 弧的线宽（f32）。槽 `0x1bb2b4` = `0x3e99999a` = `0.3f32`；
/// `movss 0x1bb2b4(%rip),%xmm5` @ `0x4b3662` / `0x4b36f3` / `0x4b3780`。**逐位（立即数）**
pub const ARC_WIDTH: f32 = 0.3;

/// 抗锯齿开关：`xor %ecx,%ecx` @ `0x4b366a`（每次调用前都清零）⇒ **关**。**观测**
pub const ARC_ANTIALIASED: bool = false;

/// 段数。三段方位角为 `A0 = V/120`、`A0 + 2π/3`、`A0 + 4π/3`。**逐位（立即数）**
pub const SEGMENT_COUNT: usize = 3;

/// 相邻两段的方位角差 `2π/3`。槽 `0x19f9e8` = `2.0943951023931953`。**逐位（立即数）**
pub const SEGMENT_STEP_RAD: f64 = 2.0943951023931953;

/// `A2 = A0 + 4π/3` 直接用的一条独立常量。槽 `0x19fbf8` = `4.1887902047863905`。**逐位（立即数）**
pub const SEGMENT_STEP2_RAD: f64 = 4.1887902047863905;

/// `A0 = V / 120.0`。槽 `0x19f620` = `120.0`，`divsd` @ `0x4b2e9d`。**逐位（立即数）**
pub const ANGLE_DIVISOR: f64 = 120.0;

/// 半张角的下限 / 默认值 `π/6`（30°）。槽 `0x19f2e8` = `0.5235987755982988`。**逐位（立即数）**
pub const HALF_ANGLE_MIN_RAD: f64 = 0.5235987755982988;

/// 半张角的封顶 `1.0733774899765125`（≈61.5°）。槽 `0x19f0a8`，`minsd` @ `0x4b359c`。**逐位（立即数）**
pub const HALF_ANGLE_MAX_RAD: f64 = 1.0733774899765125;

/// 半张角随 `V` 增长的除数 `60.0`。槽 `0x19f918`，`divsd` @ `0x4b358c`。**逐位（立即数）**
pub const HALF_ANGLE_GROWTH_DIVISOR: f64 = 60.0;

/// 绘制半径 = `PosInfo.radius × 1.5`
/// * 弧：`mulss 0x1b9b98(%rip)` @ `0x4b35be`，槽 `0x1b9b98` = `1.5f32`。**逐位（立即数）**
/// * 箭头：`mulsd 0x19f8e0(%rip)` @ `0x4b3083`，槽 `0x19f8e0` = `1.5f64`。**逐位（立即数）**
/// 两者是**同一个 1.5**，所以环心半径与箭头基半径共用一个量。
pub const RADIUS_SCALE: f64 = 1.5;

/// 箭头（`0x4b9a70`）的张角半宽 = `π/30`（6°，即整口 12°）。
/// 槽 `0x19fb68` = `0.20943951023931953`，`addsd` @ `0x4b9ac0`（加）
/// 与 `0x19fc80` = `-0.20943951023931953`，`addsd` @ `0x4b9b74`（减）。**逐位（立即数）**
pub const ARROW_HALF_SPREAD_RAD: f64 = 0.20943951023931953;

/// 箭头外沿比环心半径多出的量 `0.5`。槽 `0x19f6d0`，`addsd` @ `0x4b9b5c`。**逐位（立即数）**
pub const ARROW_RADIUS_DELTA: f64 = 0.5;

// ---------------------------------------------------------------------------
// 基础类型
// ---------------------------------------------------------------------------

/// 二维点。
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Vec2 {
    pub x: f64,
    pub y: f64,
}

impl Vec2 {
    pub const fn new(x: f64, y: f64) -> Self {
        Self { x, y }
    }
    /// 极坐标偏移：`self + r·(cos θ, sin θ)`。
    pub fn polar(self, r: f64, theta: f64) -> Self {
        Self {
            x: self.x + r * theta.cos(),
            y: self.y + r * theta.sin(),
        }
    }
}

/// RGBA 颜色，分量已经归一化到 `[0, 1]`（与 Godot `Color` 同域）。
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

    /// 把打包成 `u32` 的颜色（低字节 = R）展开成 `Color`。
    ///
    /// 依据：`0x4b347a` 起读 `-0x4(%rcx,%r8,8)` 的第 0 字节（`movzbl`）与
    /// 第 1..2 字节（`movzwl`），转 f32 后 `divps {255,255,255,1}`（槽 `0x19c7c0`）
    /// ⇒ 三个通道各除以 255。**观测**（第 4 通道未参与除法 ⇒ 直接取 1.0，**推断**，与真帧不透明一致）
    pub fn from_packed_rgb(packed: u32) -> Self {
        Self {
            r: (packed & 0xff) as f32 / 255.0,
            g: ((packed >> 8) & 0xff) as f32 / 255.0,
            b: ((packed >> 16) & 0xff) as f32 / 255.0,
            a: 1.0,
        }
    }
}

/// 一个待绘制图元。字段即 `CanvasItem` 调用实参，客户端可一对一映射。
#[derive(Clone, Debug, PartialEq)]
pub enum Primitive {
    /// `CanvasItem::draw_arc(center, radius, start_angle, end_angle, point_count, color, width, antialiased)`
    Arc {
        center: Vec2,
        radius: f64,
        start_angle: f64,
        end_angle: f64,
        point_count: u32,
        color: Color,
        width: f64,
        antialiased: bool,
    },
    /// `CanvasItem::draw_polygon(points, colors)` —— 实心多边形。
    Polygon {
        points: Vec<Vec2>,
        colors: Vec<Color>,
    },
}

// ---------------------------------------------------------------------------
// 几何
// ---------------------------------------------------------------------------

/// 三段弧的方位角 `A_i`（弧度）。
///
/// `A0 = V / 120`；`A1 = A0 + 2.0943951023931953`；`A2 = A0 + 4.1887902047863905`。
/// 指令：`0x4b2e9d divsd` / `0x4b2eb1 addsd` / `0x4b2ebe addsd`。
/// **逐位（立即数）**；三段间隔正好 `2π/3`（120°）。
pub fn segment_angles(v: f64) -> [f64; SEGMENT_COUNT] {
    let a0 = v / ANGLE_DIVISOR;
    [a0, a0 + SEGMENT_STEP_RAD, a0 + SEGMENT_STEP2_RAD]
}

/// 单段弧的半张角 `H = min(π/6 + (V − base)/60, 1.0733774899765125)`。
///
/// `base` = 该士兵在哈希表里的"起始量"（`map[i]`，读 `-0x8(%r8)`）；
/// 查不到时 `H` 直接取 `π/6`（`0x4b34e6 je 0x4b35b4`）。
/// 指令：`0x4b3586 subsd` / `0x4b358c divsd` / `0x4b3594 addsd` / `0x4b359c minsd`。
/// **逐位（立即数）**。
pub fn half_angle(v: f64, base: Option<f64>) -> f64 {
    match base {
        None => HALF_ANGLE_MIN_RAD,
        Some(b) => {
            let h = HALF_ANGLE_MIN_RAD + (v - b) / HALF_ANGLE_GROWTH_DIVISOR;
            if h < HALF_ANGLE_MAX_RAD {
                h
            } else {
                HALF_ANGLE_MAX_RAD
            }
        }
    }
}

/// 实际送进 `draw_arc` 的半径：`f32(pos_radius) × 1.5f32`，随后按 `f64` 使用。
///
/// 注意是**先转 f32 再乘**（`cvtsd2ss` @ `0x4b35ba`，`mulss` @ `0x4b35be`），
/// 与箭头侧的 `f64×1.5`（`0x4b3083 mulsd`）不是同一条算式；两者各按各自精度实现。
pub fn drawn_radius(pos_radius: f64) -> f64 {
    (pos_radius as f32 * RADIUS_SCALE as f32) as f64
}

/// 箭头（实心多边形）的三个顶点，按原版 **push 顺序**。
///
/// `0x4b9a70` 里逐点 `center + r·(cos θ, sin θ)` 后 `push`：
///
/// 1. `P0 = C + r·(cos θ, sin θ)`                      —— 顶点落在环心半径上
/// 2. `P1 = C + (r+0.5)·(cos(θ−12°), sin(θ−12°))`
/// 3. `P2 = C + (r+0.5)·(cos(θ+12°), sin(θ+12°))`
///
/// ⚠️ 2026-11-28 更正（T108）：旧注释写 `∓6°`、本段末尾又写"张 12°"，**都错了**。
/// 槽 `0x19fb68` 的 8 字节是 `d5 eb 7b f3 e9 ce ca 3f` = `0.20943951023931953` = **12°**
/// ⇒ 半张角 12°、总张角 24°（与 `docs/16` §12 的"±12°"一致）。判据 = 常量位模式，
/// 见 `tests/entity_drawer.rs::arrow_head_is_the_three_points_from_0x4b9a70`。
///
/// 指令：`0x4b9b13`（P0）/ `0x4b9b56`（`r += 0.5`）/ `0x4b9b6e`（`θ − 12°`，立即数在槽 `0x19fc80`）/
/// `0x4b9b92`（P1）/ `0x4b9bcf`（P2）。**观测**（指令顺序 + 立即数地址）
///
/// 形态：**向心三角**（尖端在环心半径上，底边在外侧 `r+0.5`、张 24°）。
/// 与真帧实测"外沿等半径扇形、外径/环心 = 1.55"独立吻合（**推断**，见 docs/16-client.md §12）。
pub fn arrow_head(center: Vec2, r: f64, theta: f64) -> [Vec2; 3] {
    let r_outer = r + ARROW_RADIUS_DELTA;
    [
        center.polar(r, theta),
        center.polar(r_outer, theta - ARROW_HALF_SPREAD_RAD),
        center.polar(r_outer, theta + ARROW_HALF_SPREAD_RAD),
    ]
}

/// 一次绘制调用的全部输入。对应 `EntityDrawer::draw` 内层循环取到的一具士兵。
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct EntityRingInput {
    /// 棋盘坐标（`PosInfo` 的第 1、2 个 f64；栈槽 `0xb0` / `0xa8`）。
    pub center: Vec2,
    /// `PosInfo` 的第 3 个 f64（栈槽 `0x90` → `0x60`）——**未标定的半径量**。
    pub pos_radius: f64,
    /// 驱动张开/闭合的时间量 `V`（`0x4b2e10` 返回的 f64，栈槽 `0x128`）。
    pub v: f64,
    /// 该士兵在哈希表里的起始量；`None` ⇒ `H` 取 `π/6`。
    pub base: Option<f64>,
    /// 该士兵的颜色（哈希表里取出的打包 RGB）。
    pub color: Color,
}

/// 三段弧的图元清单。
///
/// 每段：`start = A_i − H`、`end = A_i + H`、`point_count = 10`、`width = 0.3`、
/// `antialiased = false`。**逐位（立即数）**
pub fn ring_primitives(input: EntityRingInput) -> Vec<Primitive> {
    let h = half_angle(input.v, input.base);
    let r = drawn_radius(input.pos_radius);
    segment_angles(input.v)
        .iter()
        .map(|&a| Primitive::Arc {
            center: input.center,
            radius: r,
            start_angle: a - h,
            end_angle: a + h,
            point_count: ARC_POINT_COUNT,
            color: input.color,
            width: ARC_WIDTH as f64,
            antialiased: ARC_ANTIALIASED,
        })
        .collect()
}

/// 三个箭头（实心多边形）的图元清单，角度与三段弧一一对应。
///
/// 原版为每个箭头 push 同一个颜色 3 份（`0x4b9c19` / `0x4b9c3c` / `0x4b9c5c`），
/// 均在 `movupd (%r14)` 后 push。**观测**
pub fn arrow_primitives(input: EntityRingInput) -> Vec<Primitive> {
    let r = input.pos_radius * RADIUS_SCALE;
    segment_angles(input.v)
        .iter()
        .map(|&a| Primitive::Polygon {
            points: arrow_head(input.center, r, a).to_vec(),
            colors: vec![input.color; 3],
        })
        .collect()
}

/// 本地非电脑玩家当前行动士兵的全部图元。Linux `0x4b366c..0x4b378a`
/// 先发三段弧，满足本地归属条件时回跳 `0x4b2fa1` 再发三个箭头。
pub fn entity_primitives(input: EntityRingInput) -> Vec<Primitive> {
    let mut out = ring_primitives(input);
    out.extend(arrow_primitives(input));
    out
}

/// 半张角从张开到闭合走过的总角度（弧度）——给客户端做动画插值用。
///
/// `= 1.0733774899765125 − π/6`（≈31.5°）。**逐位**
pub const HALF_ANGLE_SWEEP_RAD: f64 = HALF_ANGLE_MAX_RAD - HALF_ANGLE_MIN_RAD;

// ===========================================================================
// §2  本模块其余 9 个函数：地址表 + 逐个规格
// ===========================================================================
//
// 名字来源：**2.0.60 Android arm64 未 strip 的 `.symtab`**
// （`.rea-work/apk/arm64/lib/arm64-v8a/libgraphwarrust.so`，14,992 KB）。
// 地址来源：Linux x86-64 `2026-08-28/libgraphwarrust.so`（`sha256 9a538115…`）。
// 两边 `src/*.rs` 的 `panic::Location` 三元组 2,035 个、交集 2,035、差 0
// ⇒ 同一份源码，所以**跨架构按语义指纹定位**是合法的，只需逐条给判据。
//
// 判据的写法（本节 9 条全部这样验过，不只靠函数大小——`docs/02` §19 已证否）：
//   * arm64 侧用 `llvm-objdump --arch-name=aarch64` 反汇编（大小取自 `.symtab` 的 `st_size`）；
//   * 把 arm64 的**结构性指纹**（调用了哪些具名函数、`.rodata` 里的浮点常量、
//     方法名字符串的**内容与长度**）搬到 x86 侧找唯一匹配；
//   * 最强的一条是 `process`：它在 arm64 与 x86 两侧**同址性**地各调
//     `get_entity_{skin,face,hat}_sprite` 2 次、`get_entity_name_label` 2 次、
//     `update_sprite` 3 次、`update_name_label` 2 次。多重集逐一相等 ⇒
//     这一次校验同时钉死了 6 个地址，而不是 6 个独立的猜测。

/// `EntityDrawer` 10 个有源级名字的方法：`(源级名, x86 vaddr, arm64 st_size)`。
///
/// 第 2 列是 **x86-64** 的虚地址；Ghidra 里要 `+0x100000`。
/// 第 3 列是 arm64 的字节数，留着是为了让人一眼看出 x86/arm64 的比值都落在
/// `1.02 … 1.28`（不是判据，只是自洽检查）。
pub const ENTITY_DRAWER_FUNCS: [(&str, u32, u32); 10] = [
    // 唯一的 Godot 虚函数 `_draw`：只画环 + 箭头，不画贴图
    ("draw", 0x4b_2890, 5300),
    // `_ready`：连 1 个信号 + 订 6 个后端事件
    ("ready", 0x4b_4130, 2100),
    // `_process`：每帧驱动 4 个子节点的位置/缩放/可见性
    ("process", 0x4b_4b60, 3696),
    // 把一具士兵的贴图节点摆到棋盘坐标对应的像素位置
    ("update_sprite", 0x4b_9530, 632),
    // 把名字标签摆到士兵上方/下方，并做死亡淡出
    ("update_name_label", 0x4b_9810, 496),
    // 画一支向心三角（`draw_polygon`）——`draw` 的 3 个箭头就是它
    ("draw_offset_triangle", 0x4b_9a70, 816),
    ("get_entity_hat_sprite", 0x4b_9e70, 1236),
    ("get_entity_name_label", 0x4b_a4a0, 2832),
    ("get_entity_face_sprite", 0x4b_b0a0, 1236),
    ("get_entity_skin_sprite", 0x4b_b6b0, 1236),
];

// ---------------------------------------------------------------------------
// §2.0b  四个取子节点的函数（`get_entity_*`）—— T102 落码
// ---------------------------------------------------------------------------
//
// 原版有 **4 个 lazy get-or-create 函数**，各管一张 `HashMap<i32, Gd<…>>`：
//
// | 函数 | x86 | arm64 | `st_size` | x86 FDE |
// |---|---|---|---|---|
// | `get_entity_skin_sprite` | `0x4bb6b0` | `0x4c1068` | 1236 | `0x60d` |
// | `get_entity_face_sprite` | `0x4bb0a0` | `0x4c0b94` | 1236 | `0x60d` |
// | `get_entity_hat_sprite`  | `0x4b9e70` | `0x4bfbb0` | 1236 | `0x62c` |
// | `get_entity_name_label`  | `0x4ba4a0` | `0x4c0084` | 2832 | `0xbf9` |
//
// **判别性证据（逐位）**：三个 sprite getter **逐指令同形**，只在"读哪张表"这一对上差 0x30：
//
// ```text
// skin  cmp qword ptr [rsi+0x60],0     lea rdi,[r15+0x68]
// face  cmp qword ptr [rsi+0x90],0     lea rdi,[r15+0x98]
// hat   cmp qword ptr [rsi+0xc0],0     lea rdi,[r15+0xc8]
// label             [rsi+0xd8]                          [rsi+0xf0]
// ```
//
// 步长 `0x30` = `HashMap<u32, String>` 的 48 B（`docs/16` §46.3 记过）；基址寄存器是
// `GraphwarGraphicsManager`（`0x46a8e0` = `get_module::<GraphwarGraphicsManager>`），
// `+0x18` 是 `RcBox` 数据起点 ⇒ 指令里的 `+0x60/+0x90/+0xc0/+0xd8` 对应管理器自己的
// `+0x48/+0x78/+0xa8/+0xc0` 四张表。
// 「这三格是**名字**表」= **观测**（`GraphwarGraphicsManager::set_*_graphics` 写 +0x18/+0x48/+0x78，
// `docs/16` §46.3 的链路 + `0x46a8e0` 定名）；哪一格是 skin/face/hat = 本表（`st_size` 与
// `get_skin_texture`/`get_face_texture`/`get_hat_texture` 的调用者集合两端一致）。

/// 三个 sprite getter 各自读的**名字表**位置：`[(函数名, 48 B 块起点, 指令里的 `cmp` 立即数, 层)]`。
///
/// 两个数都给，因为它们是**两个不同的事实**：
/// * **块起点** = `HashMap<u32, String>` 在 `GraphwarGraphicsManager` 里的字段偏移（0x48 / 0x78 / 0xa8）；
/// * **`cmp` 立即数** = 指令里真正出现的那个数（0x60 / 0x90 / 0xc0）= 块起点 **+ 0x18**，
///   即 `HashMap` 内部第 4 个字（`items`/`ctrl` 那一位；`+0x18` 与 [`Self`] 无关，
///   是**该结构自己**的布局）。
/// 0x30 的步长 = 一个 `HashMap<u32, String>` 的大小（48 B）。
/// 档位：块起点 = **观测**（`docs/16` §46.3 的三张 setter 表）；`cmp` 立即数 = **逐位**。
pub const ENTITY_GETTER_NAME_MAP_OFFSETS: [(&str, u32, u32, EntityChildNode); 3] = [
    ("get_entity_skin_sprite", 0x48, 0x60, EntityChildNode::SkinSprite),
    ("get_entity_face_sprite", 0x78, 0x90, EntityChildNode::FaceSprite),
    ("get_entity_hat_sprite", 0xa8, 0xc0, EntityChildNode::HatSprite),
];

/// `get_entity_name_label` 读的第 4 张表：块起点 `0xd8`（= 帽子那张 `0xa8` + 0x30）。
///
/// 指令里的两个立即数是 `[rsi+0xd8]`（块首）与 `[rsi+0xf0]`（= 0xd8 + 0x18，同一位）。
/// 档位：**逐位**（`addr_probe.py dis 0x4ba4a0`）。
pub const ENTITY_GETTER_NAME_LABEL_MAP_BASE: u32 = 0xd8;

/// 见 [`ENTITY_GETTER_NAME_LABEL_MAP_BASE`]：`cmp` 用的那个立即数（= 块起点 + 0x18）。
pub const ENTITY_GETTER_NAME_LABEL_CMP_IMMEDIATE: u32 = 0xf0;

/// 三个 sprite getter 建完节点后依次调的两个引擎方法（thunk 里那两对 `(名,长度)` 字面量）。
///
/// ```text
/// 槽 0x9bc0b8 → thunk 0x8ad2e0 → ('CanvasItem',10) + ('set_texture_filter',18)
/// 槽 0x9bc0c0 → thunk 0x89e550 → ('Sprite2D',8)   + ('set_flip_v',10)
/// 槽 0x9bb260 → thunk 0x8aeff0 → ('Node',4)       + ('add_child',9)
/// ```
///
/// ⇒ `set_texture_filter(4)` → `set_flip_v(true)` → `add_child`，**实参取**
/// [`SPRITE_TEXTURE_FILTER`] / [`SPRITE_FLIP_V`]（arm64 `0x4bfe10` / `0x4bfe30` 的立即数）。
/// 档位：槽→thunk→名字 = **逐位**；"这三个调用属于创建路径" = **观测**（调用序在 body 里）。
pub const ENTITY_GETTER_ENGINE_CALLS: [(&str, u32, &str); 3] = [
    ("set_texture_filter", 0x9bc0b8, "CanvasItem"),
    ("set_flip_v", 0x9bc0c0, "Sprite2D"),
    ("add_child", 0x9bb260, "Node"),
];

/// `EntityDrawer` 的 `_init`（**不在上面 10 个里**，是 gdext 的对象构造器）。
///
/// `0x4b3ff0`（320 B；arm64 `0x4ba8e4`，608 B）——位置在 `draw` 结束与 `ready` 之间，
/// 且体内 `call __tls_get_addr` 取对象 id 计数器、`movups` 从 `.data.rel.ro`
/// （x86 `0x95e2e0` / `0x95e2f0`）搬默认字段值写 `+0x18/+0x28/+0x48/+0x58`，
/// 与 arm64 同构 ⇒ 是 `IControl::init`（构造器），不是业务逻辑。**观测**
pub const ENTITY_DRAWER_INIT_ADDR: u32 = 0x4b_3ff0;

// ---------------------------------------------------------------------------
// §2.1  `ready`：1 个信号 + 6 个后端事件
// ---------------------------------------------------------------------------

/// `ready` 里 `Object::connect` 的信号名（x86 `0x1c2a8e` = arm64 `0x1a138a`，长 7）。
/// `mov w2,#0x7` @ arm64 `0x4babc0` / x86 同位置。**观测（字符串内容 + 长度）**
pub const RESIZED_SIGNAL: &str = "resized";

/// `resized` 的接收方法名（x86 `0x1c2a7a` = arm64 `0x1a1380`，长 10）。
/// `Callable::from_object_method` @ arm64 `0x4bab88`。**观测**
pub const RESIZED_HANDLER: &str = "on_resized";

/// `ready` 里 6 次 `GraphwarBackend::subscribe_to_event` 的事件名，**按调用顺序**。
///
/// x86 `0x1c2a95 / 0x1c2aa3 / 0x1c2ab2 / 0x1c2ac6 / 0x1c2ade / 0x1c2af6`
/// ＝ arm64 `0x1a1391 / 0x1a139f / 0x1a13ae / 0x1a13c2 / 0x1a13da / 0x1a13f2`，
/// 两侧是**同一串连续字面量**（偏移差恒为 0x7a 与 0x7a），长度逐个一致。**观测**
pub const READY_EVENTS: [&str; 6] = [
    "pos_info_event",
    "life_info_event",
    "entity_removed_event",
    "skin_graphics_info_event",
    "face_graphics_info_event",
    "hat_graphics_info_event",
];

/// `ready` 连接 resized 后、订阅后端事件前置位的 `bool` 字段偏移。
/// arm64 `0x4babd4`：`strb w8(1),[x20,#0x108]`；x86 `0x4b41be`：
/// `mov BYTE PTR [rbx+0x108],0x1`（两侧同一位置、同一字节值）。0x4b4a13 六个事件回调也置位，process 完成布局后清零。
pub const READY_FLAG_OFFSET: usize = 0x108;

// ---------------------------------------------------------------------------
// §2.2  士兵由**子节点**画，不是由 `draw()` 画（本节最重要的一条）
// ---------------------------------------------------------------------------

/// 名字标签场景路径（x86 `0x1c2bb9`，`0x4baa29` 取址）。
///
/// `get_entity_name_label` 里 `godot_core::tools::save_load::load("res://name_label.tscn")`
/// → `PackedScene::instantiate_as::<RichTextLabel>()`。**观测（字符串 + 两个具名调用）**
pub const NAME_LABEL_SCENE: &str = "res://name_label.tscn";

/// 士兵由哪几个**子节点**组成。每个实体 id 在 4 张 `HashMap<i32, Gd<…>>` 里
/// 各有一份（懒建 + 复用），`process` 每帧取出来摆位置。
///
/// ⇒ **`EntityDrawer::draw` 里没有 `draw_texture_rect` 不是漏，
/// 士兵/靶子根本不是 `draw()` 画的**——是下面这 4 个 `CanvasItem` 子节点。
/// 证据见 [`ENTITY_CHILD_NODES`] 与 `docs/16-client.md` §21。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EntityChildNode {
    /// `Sprite2D`，贴图 = `GraphwarTextureLoader::get_skin_texture`
    SkinSprite,
    /// `Sprite2D`，贴图 = `GraphwarTextureLoader::get_face_texture`
    FaceSprite,
    /// `Sprite2D`，贴图 = `GraphwarTextureLoader::get_hat_texture`
    HatSprite,
    /// `RichTextLabel`，实例自 `res://name_label.tscn`
    NameLabel,
}

impl EntityChildNode {
    /// 是否为 `Sprite2D`（三个贴图层），`false` ⇒ 名字标签。
    pub const fn is_sprite(self) -> bool {
        !matches!(self, EntityChildNode::NameLabel)
    }

    /// 懒建时取的贴图方法名（`GraphwarTextureLoader` 上的具名方法，
    /// 来自 arm64 `.symtab`：`get_skin_texture` / `get_face_texture` / `get_hat_texture`）。
    /// 名字标签没有贴图 ⇒ `None`。**观测（符号名）**
    pub const fn texture_method(self) -> Option<&'static str> {
        match self {
            EntityChildNode::SkinSprite => Some("get_skin_texture"),
            EntityChildNode::FaceSprite => Some("get_face_texture"),
            EntityChildNode::HatSprite => Some("get_hat_texture"),
            EntityChildNode::NameLabel => None,
        }
    }

    /// 这一层在 [`ENTITY_CHILD_NODES`] 里的序号（= `add_child` 顺序 = 叠放顺序）。
    /// 独立缓存表的下标，与 `0x4b503b` 后三次 getter 的调用顺序一致。
    pub const fn sprite_index(self) -> Option<usize> {
        match self {
            EntityChildNode::SkinSprite => Some(0),
            EntityChildNode::FaceSprite => Some(1),
            EntityChildNode::HatSprite => Some(2),
            EntityChildNode::NameLabel => None,
        }
    }
}

/// `EntityDrawer` 拥有的 4 类子节点，按 `process` 里**首次取用**的顺序。
/// 顺序即叠放顺序（`Node::add_child` 的先后）：皮肤在最下、帽子在最上。**观测（调用顺序）**
pub const ENTITY_CHILD_NODES: [EntityChildNode; 4] = [
    EntityChildNode::SkinSprite,
    EntityChildNode::FaceSprite,
    EntityChildNode::HatSprite,
    EntityChildNode::NameLabel,
];

/// 三个贴图 `Sprite2D` 建好后统一设的 `CanvasItem.texture_filter` = **4**。
///
/// `mov w1,#0x4` @ arm64 `0x4bfe10` → `CanvasItem::set_texture_filter`。
/// Godot 4 的 `CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS` = 4。**观测（立即数）**
/// （枚举名是查 Godot 文档得来的 = **推断**；数值本身是观测。）
pub const SPRITE_TEXTURE_FILTER: i32 = 4;

/// 三个贴图 `Sprite2D` 建好后统一 `set_flip_v(true)`。
/// `mov w1,#0x1` @ arm64 `0x4bfe30` → `Sprite2D::set_flip_v`。**观测**
pub const SPRITE_FLIP_V: bool = true;

// ---------------------------------------------------------------------------
// §2.3  镜像取决于本地真人所属队与当前回合。
// ---------------------------------------------------------------------------

/// `0x4be6e0` / arm64 `0x4c3b38` 返回四个布尔字节，见 [`crate::graphwar_draw_util`]。
/// 只有二队有本地真人，或只有二队有本地真人在行动时翻转。
///
/// 指令（x86 `0x4b9892..0x4b98c7`，arm64 `0x4bf548..0x4bf57c`）：
/// `test eax,0x10000` / `sete cl` / `cmp eax,0x1000000` / `setae dl` / `and dl,cl` /
/// `and eax,0x101` / `cmp eax,0x100` / `je` ⇒ 负号。**观测（逐条立即数）**
/// 0x4b856f..0x4b85ea 读 0x4be6e0 的本地阵营与回合标志。
pub fn team_mirror(packed: u32) -> bool {
    let only_team2 = packed & 0x101 == 0x100;
    let only_team2_on_turn = packed & 0x1_0000 == 0 && packed >= 0x100_0000;
    only_team2 || only_team2_on_turn
}

/// [`team_mirror`] 的符号形式：`-1.0` / `+1.0`（原版就是 `fneg` + `fcsel`/`xorps`）。
pub fn team_mirror_sign(packed: u32) -> f32 {
    if team_mirror(packed) { -1.0 } else { 1.0 }
}

/// 棋盘单位 → 控件像素的比例除数：`k = 控件宽 / 50.0`。
///
/// 槽 x86 `0x1b9fc8` = `0x42480000` = `50.0f32`（arm64 是 `mov w8,#0x42480000` 立即数）。
/// `divss xmm3,[0x1b9fc8]` @ x86 `0x4b9679`（`update_sprite`）
/// 与 `divss xmm0,[0x1b9fc8]` @ x86 `0x4b987d`（`update_name_label`）——**同一个常量两处用**。**观测**
pub const PIXELS_PER_UNIT_DIVISOR: f32 = 50.0;

/// 贴图缩放基准边长 `128.0`。
///
/// 它**不是一条独立常量**：arm64 用 `movi v1.2s,#0x43,lsl #24`（立即数 128.0f32，
/// 不进 `.rodata`），x86 则从槽 `0x19c630` 取一个 4-float 向量、**用它的第 2 个 lane**
/// （`0x19c630` = `0.0`、`0x19c634` = **`128.0`**、`0x19c638` = `0.0`），
/// `divps` @ x86 `0x4b972e`、`shufps …,0x55` @ `0x4b9741` 把 lane1 广播出来。**观测**
pub const SPRITE_BASE_SIZE: f32 = 128.0;

/// 贴图缩放的除数 `60.0`（槽 x86 `0x19d1b0` = `0x42700000`；arm64 `mov w8,#0x42700000`）。
/// 用在 **x 方向**：`scale.x = (sign / 60.0) · (128 / tex_width)`。
/// `divps` @ x86 `0x4b972e`。**观测**
pub const SPRITE_SCALE_DIVISOR: f32 = 60.0;

/// 贴图缩放的除数 `-60.0`（槽 x86 `0x1baacc` = `0xC2700000`；arm64 `mov w8,#-0x3d900000`）。
/// 用在 **y 方向**：`scale.y = (k / -60.0) · (128 / tex_width)`
/// ⇒ y 方向天然是负的，这就是 Godot 里"屏幕 y 向下、棋盘 y 向上"的翻转，
/// 和下面 [`sprite_transform`] 里 `h/2 − k·y` 的减号是同一件事。`divss` @ x86 `0x4b9736`。**观测**
pub const SPRITE_SCALE_DIVISOR_NEG: f32 = -60.0;

/// 一具士兵的三个 `Sprite2D` 该被摆成什么样。
///
/// 字段即 `Node2D` 调用的实参，客户端可一对一映射。
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct SpriteTransform {
    /// `Node2D::set_position`（x86 GOT `0x9bb230` / arm64 `0x7ca2a0`）
    pub position: Vec2,
    /// `Node2D::set_scale`（x86 GOT `0x9bb238` / arm64 `0x7ca50c`）
    pub scale: Vec2,
    /// `Sprite2D::set_flip_h`（arm64 `0x7bd260`）；`x > 0.0`
    pub flip_h: bool,
}

/// `update_sprite` 的算术计算，供默认特性和 Godot 节点共用。
///
/// 入参：`self` 的 `Control` 尺寸 `size`（`Control::get_size`，返回两个 `f32`）、
/// 队伍色 `packed`（[`team_mirror`]）、贴图宽度 `tex_width`（`Texture2D::get_width`，
/// `i32` → `f32` 走 `scvtf` @ arm64 `0x4bf5a4`）、棋盘坐标 `(x, y)`。
///
/// 设 `k = size.x / 50`、`s = `[`team_mirror_sign`]：
///
/// ```text
/// position = ( size.x/2 + s·k·x ,  size.y/2 − k·y )
/// scale    = ( (s·k/60)·(128/tex_w) ,  (k/−60)·(128/tex_w) )
/// flip_h   = x > 0.0
/// ```
///
/// # 2026-11-26 更正：x 分量原来**漏了 `k`**（真 bug，两个架构都对过）
///
/// 旧版写的是 `scale.x = (s/60)·(128/tex_w)` —— 于是一具士兵的精灵恒为
/// `128 × (1/60) ≈ 2.13 px` 宽（而真机帧里是 **46–54 px 量级**），看起来像"根本没画"。
/// 这个错是**客户端像素对拍**发现的（`docs/06-verification.md` (6-55)：回放屏 8.07% 差异里最重的一块就是士兵）。
///
/// 指令级复核（x86，常量从 `.rodata` 核验）：
/// ```text
/// 4b9674  movss  xmm3,[rsp]        ; size.x
/// 4b9679  divss  xmm3,[0x1b9fc8]   ; k = size.x / 50.0        （50.0f）
/// 4b9681  movaps xmm4,[0x19e880]   ; {−0.0,−0.0,−0.0,−0.0}
/// 4b9688  xorps  xmm4,xmm3         ; −k
/// 4b968e  test dl,1 / 4b9693 movaps xmm1,xmm3   ; ±k（团队镜像选择）
/// 4b96ab  movaps xmm4,xmm1         ; xmm4 = ±k
/// 4b96ae  movaps [rsp+0x60],xmm4   ; **存 ±k**（后面 scale.x 用）
/// 4b9714  movaps xmm0,[0x19c630]   ; {0.0, 128.0, 0.0, 0.0}
/// 4b9720  movss  xmm0,xmm2         ; xmm0 = {±k, 128.0, …}    ← 低 lane 是 ±k
/// 4b9724  movaps xmm2,[0x19d1b0]   ; {60.0, 0, 0, 0}
/// 4b972b  unpcklps xmm2,xmm1       ; {60.0, tex_w, …}
/// 4b972e  divps  xmm0,xmm2         ; {±k/60, 128/tex_w, …}
/// 4b9731  movaps xmm2,[rsp+0x20]   ; {k,0,0,0}
/// 4b9736  divss  xmm2,[0x1baacc]   ; k / (−60)
/// 4b9741  shufps xmm1,xmm0,0x55    ; xmm1 = 128/tex_w
/// 4b9745  mulss  xmm0,xmm1         ; scale.x = (±k/60)·(128/tex_w)   ← 带 k
/// 4b9749  mulss  xmm1,xmm2         ; scale.y = (128/tex_w)·(k/−60)
/// 4b974d  call   set_scale(Vector2)
/// ```
/// **arm64（`0x4bf418`）结构相同**：`fdiv s12,s11,s0`（k=size.x/50）→ `fneg`
/// → `fcsel s13,s0,s12,ne`（±k）→ 两个 `fmul` 都以 `s1 = 128/tex_w` 收尾
/// （`fmul s0,s0,s1` / `fmul s1,s2,s1`），即两个分量都带 `k`。
/// ⇒ 旧公式是**复原错误**，不是实现选择；已按指令改回。
///
/// **观测**（除"这套变换的含义"是 **推断**）
pub fn sprite_transform(
    size: Vec2,
    packed: u32,
    tex_width: u32,
    x: f64,
    y: f64,
) -> SpriteTransform {
    let k = size.x as f32 / PIXELS_PER_UNIT_DIVISOR;
    let s = team_mirror_sign(packed);
    let fx = x as f32;
    let fy = y as f32;
    let tex = tex_width as f32;
    let unit = SPRITE_BASE_SIZE / tex;
    SpriteTransform {
        position: Vec2::new(
            (size.x as f32 * 0.5 + s * k * fx) as f64,
            (size.y as f32 * 0.5 - k * fy) as f64,
        ),
        scale: Vec2::new(
            // ⚠️ **2026-11-26 更正**：x 分量原来漏了 `k`（写成 `s/60`），见本函数文档的
            // "2026-11-26 更正"一段 —— 两个架构的指令都表明 x 分量是 `±k/60`。
            ((s * k / SPRITE_SCALE_DIVISOR) * unit) as f64,
            ((k / SPRITE_SCALE_DIVISOR_NEG) * unit) as f64,
        ),
        flip_h: x > 0.0,
    }
}

// ---------------------------------------------------------------------------
// §2.4  名字标签的布局
// ---------------------------------------------------------------------------

/// 名字标签一帧的摆法。
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct NameLabelLayout {
    /// `Control::set_position_full`（arm64 `0x7d7278`）的 `(x, y)`；第三个实参恒 `false`
    /// （`mov w1,wzr` @ arm64 `0x4bf824`）。
    pub position: Vec2,
    /// `CanvasItem::set_modulate`（arm64 `0x7e6ff0`）的 `Color`。
    /// RGB 恒 `(1,1,1)`（`fmov v4.2s,#1.0` + `str w8(1.0)` @ arm64 `0x4bf7d4/0x4bf7e0`；
    /// x86 侧是 `0x19e880` 那组立即数），第 4 通道 = 入参 `alpha`。**观测**
    pub modulate: Color,
}

/// `update_name_label`（x86 `0x4b9810` / arm64 `0x4bf690`，496 B）的全部算术。
///
/// 设 `k = label_size.x / 50`、`s = `[`team_mirror_sign`]、
/// `mw/mh = `Control::get_minimum_size` 的两个分量（`RichTextLabel` 自己算出来的
/// 最小尺寸）、`(x, y)` = 士兵的棋盘坐标、`alpha` = 第 3 个 `f64` 实参。
///
/// ```text
/// cx      = w/2 + s·k·x − mw/2                 // 水平居中到士兵上
/// cx'     = max(cx, 0)                          // fcmp/fcsel mi @0x4bf7b4
/// x_pos   = if mw + cx' > w { w − mw } else { cx' }   // 上界，fcmp @0x4bf7d8
///
/// base    = (h/2 − k·y) + k·(−1.5) − mh/2       // 先往上 −1.5k
/// alt     = base + (k·1.75 + mh/2)              // 越界时翻到下面
/// y_pos   = if base < 0.0 { alt } else { base } // fcmp/fcsel mi @0x4bf7ec
/// ```
///
/// 末尾 `CanvasItem::set_visible(true)`（`mov w1,#0x1` @ arm64 `0x4bf840`）。
/// **观测**（算术逐条对得上；"名字压在士兵上方、越顶就翻到下方"是 **推断**）
pub fn name_label_layout(
    label_size: Vec2,
    min_size: Vec2,
    packed: u32,
    x: f64,
    y: f64,
    alpha: f64,
) -> NameLabelLayout {
    let (w, h) = (label_size.x as f32, label_size.y as f32);
    let (mw, mh) = (min_size.x as f32, min_size.y as f32);
    let k = w / PIXELS_PER_UNIT_DIVISOR;
    let s = team_mirror_sign(packed);
    let (fx, fy) = (x as f32, y as f32);

    let cx = w * 0.5 + s * k * fx - mw * 0.5;
    let cx = if cx < 0.0 { 0.0 } else { cx };
    let x_pos = if mw + cx > w { w - mw } else { cx };

    let base = (h * 0.5 - k * fy) + k * (-1.5) - mh * 0.5;
    let alt = base + (k * 1.75 + mh * 0.5);
    let y_pos = if base < 0.0 { alt } else { base };

    NameLabelLayout {
        position: Vec2::new(x_pos as f64, y_pos as f64),
        modulate: Color::new(1.0, 1.0, 1.0, alpha as f32),
    }
}

// ---------------------------------------------------------------------------
// §2.5  死亡淡出
// ---------------------------------------------------------------------------

/// 死亡淡出持续多少个"刻"：`cmp w8,#0x3c` @ arm64 `0x4bbb38`（`0x3c` = 60）。**观测**
pub const DEATH_FADE_TICKS: u32 = 60;

/// 淡出的除数 `-60.0`：`mov x8,#-0x3fb2000000000000` ⇒ `0xC04E000000000000` = `-60.0f64`
/// @ arm64 `0x4bb850`，`fdiv d0,d0,d12` @ `0x4bbb44`。**逐位**
///
/// 注意它与 [`SPRITE_SCALE_DIVISOR_NEG`] 的 `-60.0f32`（`0xC2700000`）**不是**同一个常量：
/// 一个是 `f64` 位型、一个是 `f32` 位型，只是数值相等。
pub const DEATH_FADE_DIVISOR: f64 = -60.0;

/// 死亡后第 `dead_ticks` 刻的名字标签不透明度。
///
/// `process` 的死亡分支（arm64 `0x4bbb24..0x4bbb54`）：
///
/// ```text
/// t = current_tick.saturating_sub(death_tick)   // subs + csel lo @0x4bbb30/0x4bbb34
/// if t >= 60 { hide label }                     // b.hs @0x4bbb3c
/// alpha = max(1.0 + t/(−60.0), 0.0)             // ucvtf/div/add/fmaxnm @0x4bbb40..0x4bbb4c
/// if alpha <= 0.0 { skip }                      // fcmp/b.le @0x4bbb50
/// ```
///
/// 本函数对 `t >= 60` 直接返回 `0.0`（原版走的是"藏起来"那条分支，**不**调
/// `update_name_label`；两者对外等价，但分支结构不同——写在这里注明差异）。
/// **观测**
pub fn death_alpha(dead_ticks: u32) -> f64 {
    if dead_ticks >= DEATH_FADE_TICKS {
        return 0.0;
    }
    let a = dead_ticks as f64 / DEATH_FADE_DIVISOR + 1.0;
    if a > 0.0 {
        a
    } else {
        0.0
    }
}

// ---------------------------------------------------------------------------
// §2.6  `draw_offset_triangle` = `draw()` 里那 3 个箭头
// ---------------------------------------------------------------------------

/// `draw_offset_triangle`（x86 `0x4b9a70` / arm64 `0x4bf880`，816 B）画的那一个图元。
///
/// 它就是 [`arrow_head`] 的三个顶点 + **同一个颜色 3 份**，最后
/// `Object::call("draw_polygon", [PackedVector2Array, PackedColorArray])`：
///
/// * 方法名 `"draw_polygon"`（12 字节）：x86 `0x1c2bad`，`mov ecx,0xc` @ `0x4b9d41`；
///   arm64 `0x1a14a9`，`mov w2,#0xc` @ `0x4bfa94`。**观测**
/// * 三次 push 颜色都取同一个源：x86 `movupd xmm0,[r14]` @ `0x4b9c1e/0x4b9c3c/0x4b9c5c`；
///   arm64 `ldr q0,[x20]` @ `0x4bf9c8/0x4bf9e0`。**观测**
/// * 角度常量：`+0.20943951023931953` 槽 x86 `0x19fb68`（`addsd` @ `0x4b9ac0`）、
///   `−0.20943951023931953` 槽 x86 `0x19fc80`（`addsd` @ `0x4b9b74`）——两个**独立**槽，
///   不是同一个值的正负号。**逐位**
/// * `r += 0.5`：槽 x86 `0x19f6d0` = `0.5f64`，`addsd` @ `0x4b9b5c`。**逐位**
///
/// ⇒ 既有 [`arrow_head`] / [`arrow_primitives`] 的几何结论**不需要改**，
/// 本节只是把这个"匿名包装函数 `0x4b9a70`"的**真名**补上。**观测**
pub fn offset_triangle(center: Vec2, r: f64, theta: f64, color: Color) -> Primitive {
    Primitive::Polygon {
        points: arrow_head(center, r, theta).to_vec(),
        colors: vec![color; 3],
    }
}

// ---------------------------------------------------------------------------
// §2.7  诚实清单
// ---------------------------------------------------------------------------

/// 尚缺直接证据的标识。清理条件由 0x444468/0x444658 调位置管理器 0x3c62b0 确定。
pub const UNKNOWNS: [&str; 3] = [
    "TimeProbe 打印的具体格式串",
    "四张子节点表的原始标识符",
    "ready 后 +0x108 脏标志的原始标识符",
];

/// Linux 0x4ba771..0x4bac91。只有士兵所属玩家有 NameInfo 时才建立标签。
/// ColorInfo 未命中使用不透明黑色。实际 RichTextLabel 调用见 get_entity_name_label。
#[derive(Debug, Clone, PartialEq)]
pub struct NameLabelContent {
    pub text: String,
    pub color: Color,
    pub font_size: i32,
    pub outline_size: i32,
    pub outline_color: Color,
}

impl NameLabelContent {
    pub fn for_soldier(
        id: u32,
        width: f32,
        soldiers: &crate::graphwar_soldier_manager::SoldierTable,
        names: &crate::graphwar_name_manager::GraphwarNameManager,
        colors: &crate::graphwar_color_manager::GraphwarColorManager,
    ) -> Option<Self> {
        let owner = soldiers.owner_of(id)?;
        let name = names.name_of(owner)?;
        Some(Self {
            text: format!(" {name} "),
            color: Color::from_packed_rgb(colors.color_of(owner).map_or(0, |c| c.to_u32())),
            font_size: (width / PIXELS_PER_UNIT_DIVISOR) as i32,
            outline_size: 2,
            outline_color: Color::from_packed_rgb(0),
        })
    }
}

// ---------------------------------------------------------------------------
// 活体容器读取接缝（Wave 4 Slice 2：直接消费 PlanePos/Life/Turn/Graphics/Name/Color/Texture）
// ---------------------------------------------------------------------------

/// `EntityDrawerCore` 面向引擎（或测试记录器）的宿主接缝。
pub trait EntityDrawerHost {
    fn queue_redraw(&mut self);
    fn create_sprite(
        &mut self,
        entity_id: u32,
        layer: EntityChildNode,
        texture_path: &str,
        texture_filter: i32,
        flip_v: bool,
    ) -> (u64, u32);
    fn update_sprite(&mut self, handle: u64, transform: SpriteTransform, visible: bool);
    fn set_sprite_visible(&mut self, handle: u64, visible: bool);
    fn create_name_label(&mut self, entity_id: u32, content: &NameLabelContent) -> (u64, Vec2);
    fn get_name_label_min_size(&self, handle: u64) -> Vec2;
    fn update_name_label(&mut self, handle: u64, layout: NameLabelLayout, visible: bool);
    fn name_label_visible(&self, handle: u64) -> bool;
    fn set_name_label_visible(&mut self, handle: u64, visible: bool);
    fn queue_free_node(&mut self, handle: u64);
    fn draw_set_transform(&mut self, position: Vec2, rotation: f32, scale: Vec2);
    fn draw_arc(
        &mut self,
        center: Vec2,
        radius: f64,
        start_angle: f64,
        end_angle: f64,
        point_count: u32,
        color: Color,
        width: f64,
        antialiased: bool,
    );
    fn draw_polygon(&mut self, points: &[Vec2], colors: &[Color]);
}

/// `EntityDrawerCore::process_live` 的活体管理器上下文。
pub struct EntityProcessContext<'a> {
    pub size: Vec2,
    pub team_overview: u32,
    pub show_names: bool,
    pub pos_mgr: &'a crate::graphwar_plane_pos_manager::GraphwarPlanePosManager,
    pub life: &'a crate::graphwar_life_manager::LifeState,
    pub graphics: &'a crate::graphwar_graphics_manager::GraphwarGraphicsManager,
    pub names: &'a crate::graphwar_name_manager::GraphwarNameManager,
    pub colors: &'a crate::graphwar_color_manager::GraphwarColorManager,
    pub soldiers: &'a crate::graphwar_soldier_manager::SoldierTable,
    pub tick_handler: &'a crate::graphwar_tick_handler::GraphwarTickHandler,
    pub textures: &'a crate::graphwar_texture_loader::GraphwarTextureLoader,
}

/// `EntityDrawerCore::draw_live` 的活体管理器上下文。
pub struct EntityDrawContext<'a> {
    pub size: Vec2,
    pub team_overview: u32,
    pub pos_mgr: &'a crate::graphwar_plane_pos_manager::GraphwarPlanePosManager,
    pub life: &'a crate::graphwar_life_manager::LifeState,
    pub turns: &'a crate::graphwar_turn_manager::GraphwarTurnManager,
    pub soldiers: &'a crate::graphwar_soldier_manager::SoldierTable,
    pub colors: &'a crate::graphwar_color_manager::GraphwarColorManager,
    pub local_players: &'a [u32],
    pub ai_players: &'a [u32],
    /// GraphwarGameStateManager +0x48。重复 ID 只影响表长。
    pub pending_fire: &'a [u32],
    pub tick_handler: &'a crate::graphwar_tick_handler::GraphwarTickHandler,
}

impl EntityDrawContext<'_> {
    /// 0x4b2e10..0x4b35ae。先按位置表更新时钟，再按生命和回合决定画谁。
    /// 每次待提交时都删除旧起点。第一次不在名单时写入这一帧的 V。
    fn rings(
        &self,
        closing_ticks: &mut std::collections::HashMap<u32, f64>,
    ) -> Vec<(u32, EntityRingInput, bool)> {
        let v = self.tick_handler.get_fractional_tick();
        let mut rings = Vec::new();
        for id in self.pos_mgr.get_all_positions() {
            let Some(pos) = self.pos_mgr.get_position(id) else {
                continue;
            };
            let alive = self.life.get_alive(id);
            let on_turn = self.turns.is_on_turn(id);
            if self.pending_fire.contains(&id) {
                closing_ticks.remove(&id); // 0x4b321d
            } else {
                closing_ticks.entry(id).or_insert(v); // 0x4b32dd
            }
            if !crate::graphwar_life_manager::is_drawable_alive_byte(alive) || !on_turn {
                continue;
            }
            let owner = self.soldiers.owner_of(id);
            let color = owner
                .and_then(|o| self.colors.color_of(o))
                .map(|c| Color::from_packed_rgb(c.to_u32()))
                .unwrap_or_else(|| Color::from_packed_rgb(0));
            let local =
                owner.is_some_and(|p| self.local_players.contains(&p) && !self.ai_players.contains(&p));
            let input = EntityRingInput {
                center: Vec2::new(pos[0], pos[1]),
                pos_radius: pos[2],
                v,
                base: closing_ticks.get(&id).copied(),
                color,
            };
            rings.push((id, input, local));
        }
        rings
    }
}

#[derive(Clone, Debug)]
struct SpriteSlot {
    handle: u64,
    tex_width: u32,
}

/// 原版 `EntityDrawer` 的活体纯 Rust 内核。
///
/// 复原了原版 `dirty` 标志、`ready` 六条事件置脏、`process` 的存活精灵与名字标签更新、
/// 死亡 60 tick 名字标签无条件淡出、4 组缓存随位置表 `retain` 清理与 `queue_free`，
/// 以及 `draw` 的回合旋转弧与本地人类专属偏移三角绘制。
#[derive(Clone, Debug)]
pub struct EntityDrawerCore {
    pub dirty: bool,
    closing_ticks: std::collections::HashMap<u32, f64>,
    sprites: [std::collections::HashMap<u32, SpriteSlot>; 3],
    name_labels: std::collections::HashMap<u32, u64>,
}

impl Default for EntityDrawerCore {
    fn default() -> Self {
        Self::new()
    }
}

impl EntityDrawerCore {
    /// 构造默认内核（`dirty = true`）。
    pub fn new() -> Self {
        Self {
            dirty: true,
            closing_ticks: std::collections::HashMap::new(),
            sprites: Default::default(),
            name_labels: Default::default(),
        }
    }

    /// 置脏（供 `GraphwarPlane::clear_state`、`GraphwarPlane::update_entities`、`on_resized` 与后端事件闭包调用）。
    pub fn mark_dirty(&mut self) {
        self.dirty = true;
    }

    /// 处理一条后端事件名：若属于 `READY_EVENTS` 六条之一则置脏并返回 `true`。
    pub fn on_backend_event(&mut self, event_name: &str) -> bool {
        if READY_EVENTS.contains(&event_name) {
            self.dirty = true;
            true
        } else {
            false
        }
    }

    /// 当前缓存的 `Sprite2D` 节点数。
    pub fn sprite_node_count(&self) -> usize {
        self.sprites.iter().map(|table| table.len()).sum()
    }

    /// 当前缓存的 `RichTextLabel` 名字节点数。
    pub fn name_label_count(&self) -> usize {
        self.name_labels.len()
    }

    /// 诊断入口。返回本次离开待提交名单后首次绘制的小数 tick。
    pub fn turn_start_tick(&self, entity_id: u32) -> Option<f64> {
        self.closing_ticks.get(&entity_id).copied()
    }

    pub fn label_for(
        &mut self,
        id: u32,
        ctx: &EntityProcessContext<'_>,
        host: &mut dyn EntityDrawerHost,
    ) -> Option<(u64, Vec2)> {
        if let Some(&handle) = self.name_labels.get(&id) {
            if !self.dirty {
                return Some((handle, host.get_name_label_min_size(handle)));
            }
            host.queue_free_node(handle);
            self.name_labels.remove(&id);
        }
        let content =
            NameLabelContent::for_soldier(id, ctx.size.x as f32, ctx.soldiers, ctx.names, ctx.colors)?;
        let (handle, size) = host.create_name_label(id, &content);
        self.name_labels.insert(id, handle);
        Some((handle, size))
    }

    /// 执行一次活体 `EntityDrawer::process`：同步精灵与名字标签、执行死亡淡出、清理已移除实体并请求重绘。
    pub fn process_live(&mut self, ctx: &EntityProcessContext<'_>, host: &mut dyn EntityDrawerHost) {
        use crate::graphwar_graphics_manager::GraphicsKind;

        for id in ctx.pos_mgr.get_all_positions() {
            let Some(pos) = ctx.pos_mgr.get_position(id) else { continue };
            let alive = crate::graphwar_life_manager::is_drawable_alive_byte(ctx.life.get_alive(id));

            if self.dirty {
                for (layer_idx, (child_kind, gfx_kind)) in [
                    (EntityChildNode::SkinSprite, GraphicsKind::Skin),
                    (EntityChildNode::FaceSprite, GraphicsKind::Face),
                    (EntityChildNode::HatSprite, GraphicsKind::Hat),
                ]
                .into_iter()
                .enumerate()
                {
                    let slot = match self.sprites[layer_idx].entry(id) {
                        std::collections::hash_map::Entry::Occupied(o) => o.into_mut(),
                        std::collections::hash_map::Entry::Vacant(v) => {
                            let Some(name) = ctx.graphics.table(gfx_kind).get(&id) else {
                                continue;
                            };
                            let path = match gfx_kind {
                                GraphicsKind::Skin => ctx.textures.get_skin_texture(name),
                                GraphicsKind::Face => ctx.textures.get_face_texture(name),
                                GraphicsKind::Hat => ctx.textures.get_hat_texture(name),
                            };
                            let Some(path) = path else { continue };
                            let (handle, tex_width) = host.create_sprite(
                                id,
                                child_kind,
                                path,
                                SPRITE_TEXTURE_FILTER,
                                SPRITE_FLIP_V,
                            );
                            v.insert(SpriteSlot { handle, tex_width })
                        }
                    };
                    let (handle, tex_width) = (slot.handle, slot.tex_width);
                    if alive {
                        let transform =
                            sprite_transform(ctx.size, ctx.team_overview, tex_width, pos[0], pos[1]);
                        host.update_sprite(handle, transform, true);
                    } else {
                        host.set_sprite_visible(handle, false);
                    }
                }
            } else if alive {
                continue;
            }
            let Some((handle, min_size)) = self.label_for(id, ctx, host) else {
                continue;
            };
            // 0x4b5306..0x4b5373 的死亡路径不再检查活体的 show_names。
            let alpha = if alive {
                ctx.show_names.then_some(1.0)
            } else {
                ctx.life.get_death_tick(id).map(|death_tick| {
                    death_alpha(ctx.tick_handler.current_tick.saturating_sub(death_tick))
                })
            };
            if let Some(alpha) = alpha.filter(|a| *a > 0.0) {
                let layout =
                    name_label_layout(ctx.size, min_size, ctx.team_overview, pos[0], pos[1], alpha);
                host.update_name_label(handle, layout, true);
            } else if alive || host.name_label_visible(handle) {
                host.set_name_label_visible(handle, false);
            }
        }

        self.dirty = false;
        for table in &mut self.sprites {
            table.retain(|&id, slot| {
                let keep = ctx.pos_mgr.get_position(id).is_some();
                if !keep {
                    host.queue_free_node(slot.handle);
                }
                keep
            });
        }
        self.name_labels.retain(|&id, &mut handle| {
            let keep = ctx.pos_mgr.get_position(id).is_some();
            if !keep {
                host.queue_free_node(handle);
            }
            keep
        });

        host.queue_redraw();
    }

    /// 执行一次活体 `EntityDrawer::draw`：发棋盘变换，为存活且当回合实体绘制 3 段旋转弧，
    /// 并为本地人类玩家的实体额外绘制 3 个偏移三角。
    ///
    /// 返回本次发出的弧与多边形原语总数。
    pub fn draw_live(&mut self, ctx: &EntityDrawContext<'_>, host: &mut dyn EntityDrawerHost) -> usize {
        let k = ctx.size.x as f32 / PIXELS_PER_UNIT_DIVISOR;
        let sx = team_mirror_sign(ctx.team_overview) * k;
        host.draw_set_transform(
            Vec2::new(ctx.size.x * 0.5, ctx.size.y * 0.5),
            0.0,
            Vec2::new(sx as f64, (-k) as f64),
        );

        let mut emitted = 0usize;
        for (_, input, is_local_human) in ctx.rings(&mut self.closing_ticks) {
            for prim in ring_primitives(input) {
                if let Primitive::Arc {
                    center,
                    radius,
                    start_angle,
                    end_angle,
                    point_count,
                    color,
                    width,
                    antialiased,
                } = prim
                {
                    host.draw_arc(
                        center,
                        radius,
                        start_angle,
                        end_angle,
                        point_count,
                        color,
                        width,
                        antialiased,
                    );
                    emitted += 1;
                }
            }
            if is_local_human {
                for prim in arrow_primitives(input) {
                    if let Primitive::Polygon { points, colors } = prim {
                        host.draw_polygon(&points, &colors);
                        emitted += 1;
                    }
                }
            }
        }
        emitted
    }
}


// ===========================================================================
// 原版方法体：原版 `EntityDrawer` 的 gdext 节点类（`Control` 子类）（T57 从 `src/entity_drawer.rs` 搬回）
// ===========================================================================
#[cfg(feature = "gdext-bindings")]
mod node_class {
//! 原版 `Control` 子类。Linux `panic::Location` 把 `ready`、`process`、`draw`、
//! 四个子节点 getter 与 `update_sprite` 锚在 `src/entity_drawer.rs`。
//!
//! 实机从当前客户端模块读待提交名单、本地归属、回合和标签。
//! 实机订阅六条后端事件。process 读位置、生命、计时和共用贴图加载器，按需查询外观。
//! 独立的 `pos_*`、`kernel_*`、`gate_*`、`set_ring` 接口和缺图纯色仅供无后端检查。
//! 证据范围与差异见 `docs/16-client.md` §87 和 §109。
//!
//! # 怎么打开
//!
//! ```text
//! cargo build --release --features gdext-bindings
//! cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
//! godot --headless --path client --import
//! godot --headless --path client --script res://tools/entity_drawer_check.gd
//! ```
//!
//! 默认**关闭**：不打开 `gdext-bindings` 时本文件整个不参与编译，crate 仍然零依赖。
//!
//! # 暴露给 GDScript 的契约
//!
//! ```text
//! EntityDrawer : Control
//!   @export team_color : int      # 打包队伍色（低字节 = R，见 entity_drawer::Color::from_packed_rgb）
//!   @export texture_size : int    # **兜底**纯色贴图的边长（像素），默认 8
//!   @export assets_root : String  # 资产根（默认 "res://assets"；空串 ⇒ 不碰磁盘，等价"没有 assets 的机器"）
//!   @export pos_table_enabled : bool  # true（默认）= `_draw` 读位置表；false ⇒ 走 `prep` 代偿路径
//!   @export gate_query_enabled : bool # true（默认）= 门走真 manager 查询（**attach 过才有**）；
//!                                     # false 或没 attach / 拿不到 manager ⇒ 回落 `prep`（任务 46）
//!
//!   spawn_entity(id: int, x: float, y: float) -> int   # 建 4 个子节点并摆位，返回建了几个（恒 4）
//!   remove_entity(id: int) -> bool                     # queue_free 那 4 个子节点并丢掉句柄
//!   entity_count() -> int
//!
//!   # ---- 贴图（`GraphwarTextureLoader` 三张表的入口，§51）----
//!   set_entity_look(id: int, skin: String, face: String, hat: String) -> bool
//!   entity_look(id: int) -> PackedStringArray          # [skin, face, hat]
//!   sprite_texture_path(id: int, layer: int) -> String  # 该层贴图的 resource_path（纯色兜底 = ""）
//!   texture_stats() -> PackedInt64Array                # [加载成功, 退化纯色, 缺失名字数]
//!   missing_assets() -> PackedStringArray              # 缺失的 "skins/<名>" 之类（去重、保序）
//!   assets_available() -> bool                         # 资产根下有 MANIFEST.tsv
//!   relayout() -> void                                 # 手动跑一遍「摆位置」
//!   set_entity_name(id: int, name: String) -> void
//!   set_entity_dead_ticks(id: int, ticks: int) -> float  # 走 entity_drawer::death_alpha，返回 alpha
//!
//!   # ---- 准备圈（`draw`，vaddr 0x4b2890）----
//!   set_ring(id: int, x: float, y: float, pos_radius: float, v: float) -> void
//!   set_ring_base(id: int, base: float) -> bool   # 哈希表命中 ⇒ H 走 min(π/6+(V−base)/60, 61.5°)
//!   clear_ring_base(id: int) -> bool              # 查不到 ⇒ H 恒 π/6（0x4b34e6 je 0x4b35b4）
//!   clear_ring(id: int) -> bool                   # 这具士兵**不在**准备态 ⇒ 它的环一个图元都不发
//!   ring_count() -> int
//!
//!   # ---- 位置表（`GraphwarPlanePosManager`，任务 41：`_draw`/`relayout` 的数据源）----
//!   pos_set_position(id: int, x: float, y: float, radius: float) -> bool   # 写表 + 发 PosInfo(26)
//!   pos_remove(id: int) -> bool                   # 删一格（只认 tag 14，不发事件）
//!   pos_count() -> int
//!   pos_ids_raw() -> PackedInt64Array             # get_all_positions() 的原序（**散列序**，观测用）
//!   pos_ids_sorted() -> PackedInt64Array          # 排序版（id 升序，用于诊断）
//!   pos_get_position(id: int) -> PackedFloat64Array   # [pos_x, pos_y, radius]
//!   pos_drawn_ids() -> PackedInt64Array           # 最近一次 `_draw` 实际画的 id 顺序
//!   pos_event_count() -> int                      # 表的事件队列长度（set_position 每条 +1）
//!
//!   # ---- 门控（任务 46：`get_alive` 0x454950 + `is_on_turn` 0x462b50 的真查询）----
//!   gate_attach() -> bool          # 从 KernelBus 的容器 get_module 取 Life/Turn 两份 manager
//!   gate_detach() -> bool          # 丢掉缓存（模拟"拿不到 manager"⇒ 回落 prep）
//!   gate_available() -> bool       # 有没有 attach 到两份 manager
//!   gate_enabled() -> bool         # 开关当前值（= 导出属性 gate_query_enabled）
//!   gate_set_enabled(on: bool) -> bool      # 改开关（false ⇒ 一律走 prep 近似）
//!   gate_source() -> String        # 最近一次 `_draw` 实际用的是 "managers" 还是 "prep"
//!   gate_queried() -> int          # 累计走真查询判过的 id 次数（观测点）
//!   gate_alive(id: int) -> int     # LifeManager::get_alive 的原始状态字节（1 活 / 0 死 / 2 查不到）
//!   gate_on_turn(id: int) -> bool  # TurnManager::is_on_turn（0x462b50）
//!   gate_current_players() -> PackedInt64Array    # get_current_turn_players（0x4627c0；按 +0x58 两支）
//!   gate_current_soldiers() -> PackedInt64Array   # get_current_turn_soldiers（0x4628d0；按 +0x58 两支）
//!   gate_set_alive(id: int, alive: bool) -> bool  # 真调 LifeManager::set_alive（0x454b40；验收生产者）
//!   gate_set_turn(player_id: int, soldiers: PackedInt64Array) -> bool  # add_player（验收生产者）
//!   gate_advance_turn(player_id: int) -> int      # next_turn 的轮转那一半：推进到下一个活着的士兵
//!   # ---- 回合模式 / 顺序支（任务 50：TurnData[+0x58]、set_turn 0x4638f0）----
//!   gate_turn_mode() -> int                       # get_turn_mode（0x462c10）：0 顺序 / 1 同时
//!   gate_set_turn_mode(mode: int) -> bool         # set_turn_mode（0x462d20）：写字节 + 发 TurnModeInfo(47)
//!   gate_announce_turn(player_id: int, soldier_id: int) -> bool   # set_turn（0x4638f0）
//!   gate_turn_order() -> PackedInt64Array         # 出场序表（TurnData[+0x8]/[+0x10]）
//!   gate_current_player() -> int                  # 当前玩家游标（TurnData[+0x18]）；-1 = 没有
//!   gate_sequential_state() -> bool               # 顺序支所需状态齐不齐（= 会不会回落）
//!   gate_sequential_fallback() -> bool            # 回落开关当前值（默认 true）
//!   gate_set_sequential_fallback(on: bool) -> bool  # 改回落开关（false = 逐字二进制：空集）
//!
//!   ready_call_count() / process_call_count() / resized_call_count() -> int
//!   draw_call_count() -> int                      # `_draw` 被引擎调到几次
//!   drawn_arc_total() / drawn_polygon_total() -> int
//!   last_arc_count() -> int                       # 最近一次 `_draw` 发了几条弧（一具士兵 = 3）
//!   last_arc(i: int) -> PackedFloat64Array        # 12 个数：cx, cy, r, start, end, 折点数, 线宽, AA, r, g, b, a
//!   last_polygon(i: int) -> PackedVector2Array    # 箭头顶点（棋盘坐标）
//! ```
//!
//! 计数与 `last_*` 是**观测点**：没有它们，headless 里分不清"引擎没回调 `_draw`"和
//! "回调了但一个图元都没发"，也钉不住"发出去的半径/角度/线宽是不是那几条立即数"。
//! `last_arc` 返回的是 **f32 加宽成 f64** 的值——即引擎真正收到的数，不是我们内部的 f64。
//!
//! # 写这种类必须知道的五条（**本轮全部实测**，`docs/16-client.md` §33.4）
//!
//! 1. **`Gd<Node>` 不保活。** `RawGd::drop` 的文档写死了"手动管理的对象什么也不做"
//!    （`godot-core/src/obj/raw_gd.rs`）⇒ 缓存句柄既不会延长寿命、也不会代替 `free`。
//!    节点归**父节点**所有：父节点被回收时子节点由引擎一起回收（验收脚本第 14 组断言）。
//!    所以 [`EntityDrawer::remove_entity`] 必须显式 `queue_free`。
//! 2. **句柄必须先失效再用不。** 外部把某个子节点 `free()` 掉之后再调 `relayout()`，
//!    gdext 的 balanced safeguard 会打出
//!    `Sprite2D::upcast_ref: access to instance with ID … after it has been freed`，
//!    整次 `#[func]` 调用变成 `Invalid call error code 1337`，**进程随后卡死**（60 s 超时被杀）。
//!    ⇒ 句柄与节点必须同生共死；本切片没有加 `is_instance_valid` 防御（原版也不加）。
//! 3. **树外 `add_child` 只记父子关系。** `--script` 模式的 `_initialize()` 跑在根节点进树之前，
//!    那一刻 `is_inside_tree()` 还是 false、子节点的 `_ready` / `_process` 都不会来。
//!    本类**不依赖**这些：`spawn_entity` 自己调一次 `relayout()`，位置立刻就是对的。
//! 4. **`resized` 是 `_ready` 里才连的** ⇒ 树外 `set_size` 不会自动重摆（连都还没连）。
//! 5. **不用 `set_process(true)`**：实测（把它删掉重编）`_process` 照样被调到
//!    —— Godot 4.7 对"实现了该虚方法的扩展类"自动开；原版 `ready` 的证据里也没有这一句。
//!    另外 `self.entities.get_mut(id)` 与 `self.relayout()` **不能写在同一个表达式里**
//!    （`E0499`，两次可变借用），要先结束前者的借用。



use std::cell::RefCell;
use std::collections::{BTreeMap, HashMap};
use std::rc::Rc;

use godot::classes::image::Format;
use godot::classes::{
    canvas_item::TextureFilter, Control, FileAccess, IControl, Image, ImageTexture, PackedScene,
    ResourceLoader, RichTextLabel, Sprite2D, Texture2D,
};
use godot::obj::Singleton;
use godot::prelude::*;

use crate::entity_drawer::{self, EntityChildNode, Vec2 as BoardVec2};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_life_manager::{
    is_drawable_alive_byte, LifeState, MISSING_STATE,
};
use crate::graphwar_plane_pos_manager::{
    GraphwarPlanePosManager, PlanePos,
};
use crate::graphwar_texture_loader::{GodotTextureLoader, GraphwarTextureLoader, TextureKind};
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_root_node::GraphwarRootNode;
use crate::_scaffold::turn_probe::TurnProbe as TurnManager;
use crate::graphwar_turn_manager::{Team, TurnMode};
use crate::player_showcase::{DEFAULT_FACE, DEFAULT_HAT, DEFAULT_SKIN};

// ---------------------------------------------------------------------------
// 1. 贴图：`GraphwarTextureLoader` 的三张表 + 从 `client/assets/` 加载真贴图
// ---------------------------------------------------------------------------
//
// **原版为什么是"三张 Sprite2D"而不是纯色方块**（证据链，详见 `docs/16-client.md` §51）：
//
// ```text
// GraphwarGraphicsManager::set_{skin,face,hat}_graphics   x86 0x468c70/0x468b60/0x468a50
//   → HashMap<u32 /*实体 id*/, String /*名字*/>          +0x18 / +0x48 / +0x78
//   → 事件 51 / 53 / 55（skin|face|hat_graphics_info_event）
//   → EntityDrawer::ready 订了这三张事件                  x86 0x4b4130
//        ⚠️ 订阅闭包**只置** `self[+0x108] = 1`（x86 0x4b4990），不写任何名字表
//   → EntityDrawer::get_entity_*_sprite **当场**取名字    x86 0x4bb6b0 / 0x4bb0a0 / 0x4b9e70
//        └─ get_module::<GraphwarGraphicsManager>（x86 0x46a8e0）+ 内联 get_*_graphics(实体 id)
//           三张表分别读 ctrl@+0x18/+0x48/+0x78（RcBox 数据从 +0x18 起 ⇒ 指令里是 +0x30/+0x60/+0x90）
//   → GraphwarTextureLoader::get_{skin,face,hat}_texture   arm64 0x40c1cc/0x40c0a4/0x40bf7c
//       表 +0x150 / +0x180 / +0x1b0，键是名字（String）
//   → Sprite2D.set_texture(tex)                          x86 0x4bb6b0 里内联的那段
//
// ⇒ **旧说法"EntityDrawer 有 HashMap<i32,String>（+0x30）"作废**（2026-11-08，任务 42）：
//   名字不落在 EntityDrawer 里，每次取图现查。证据见 `docs/16-client.md` §46.3。
// ```
//
// **名字从哪来**（不是玩家 id、不是队色）：皮肤/脸/帽子三张表都以**字符串**为键
// （`get_*_texture` 里是 hash + `memcmp`，可见 `src/graphwar_texture_loader.rs` §2），
// 初值 = `GraphwarPlayerConfig::new` 的三条字面量 `yellow` / `regular_eyes` / `soldier_helmet`
// （arm64 `0x39152c..0x3915a4`）。真机节点树 dump 也印证了这一点：
// `@Sprite2D@N.texture = res://skins/yellow.svg`、`faces/regular_eyes.svg`、
// `hats/soldier_helmet.svg`（`docs/16-client.md` §2.1.10，**观测**）。
//
// **贴图本体从哪来**：`new` 里 119 条 `res://skins|faces|hats|ranks/*.svg`
// （arm64 `0x40c2f4`，`src/graphwar_texture_loader.rs` §4 全表）。本客户端**不往仓库里放任何图片**
// （`AGENTS.md` 硬规矩 3）：真贴图在 `client/assets/`（使用者自己的 pck 解出来的 `.ctex`），
// 那是 gitignore 的。⇒ 这里按 `res://<dir>/<name>.svg` 换算成 `res://assets/<dir>/<name>.ctex` 去加载，
// **取不到就退回程序生成的纯色**（缺资产 / 名字不在表里 / 没 `load` 权限，全都走这条路）。

/// **兜底**纯色贴图的默认边长（像素）。原版没有这个值——真贴图 512×512（皮肤/脸/帽子），
/// `faces/no_face` 与 `ranks/*` 是 128×128（pck 解出的 `.ctex` 头 `GST2` 里读出来的，**观测**）。
/// 纯色只在"取不到真贴图"时出现，边长是**我方选择**。
pub const DEFAULT_TEXTURE_SIZE: i32 = 8;

/// 从本地解包的美术目录读取贴图。
pub const DEFAULT_ASSETS_ROOT: &str = "res://assets";

/// 本地资产清单文件名。
pub const ASSETS_MANIFEST: &str = "MANIFEST.tsv";

/// 依次尝试的容器扩展名。`.ctex` = pck 解出来的 `CompressedTexture2D`（`tools/extract_assets.py`
/// 的产物）；后三个给"手上有完整工程、直接放原件"的机器用（与 `GwAssets::TEXTURE_EXTS` 同序）。
pub const TEXTURE_EXTS: [&str; 4] = ["ctex", "png", "webp", "svg"];

/// 一个实体的外观：三张贴图的**名字**（`GraphwarTextureLoader` 三张表的键）。
///
/// 原版这三条字符串在 `EntityDrawer` 的 `HashMap<i32, String>`（`+0x30`，键 = 实体 id）里，
/// 由 `ready` 订的三个 graphics 事件写入。本切片还没有事件通道 ⇒ 由调用方用
/// [`EntityDrawer::set_entity_look`] 给；默认值 = `GraphwarPlayerConfig` 的三条默认字面量
/// （[`DEFAULT_SKIN`] / [`DEFAULT_FACE`] / [`DEFAULT_HAT`]，`src/player_showcase.rs` 里记了地址）。
#[derive(Clone, Debug, PartialEq, Eq)]
struct EntityLook {
    skin: String,
    face: String,
    hat: String,
}

impl EntityLook {
    /// `GraphwarPlayerConfig::new` 的三条默认外观名（arm64 `0x39152c..0x3915a4`）。**观测**
    fn default_look() -> Self {
        Self {
            skin: DEFAULT_SKIN.to_string(),
            face: DEFAULT_FACE.to_string(),
            hat: DEFAULT_HAT.to_string(),
        }
    }

    /// 这一层该查哪个名字。`None` = 名字标签（没有贴图）。
    fn name_for(&self, kind: EntityChildNode) -> Option<&str> {
        match kind {
            EntityChildNode::SkinSprite => Some(&self.skin),
            EntityChildNode::FaceSprite => Some(&self.face),
            EntityChildNode::HatSprite => Some(&self.hat),
            EntityChildNode::NameLabel => None,
        }
    }
}

/// 子节点种类 → `GraphwarTextureLoader` 的哪张表（`+0x150` / `+0x180` / `+0x1b0`）。
fn texture_kind(kind: EntityChildNode) -> Option<TextureKind> {
    match kind {
        EntityChildNode::SkinSprite => Some(TextureKind::Skin),
        EntityChildNode::FaceSprite => Some(TextureKind::Face),
        EntityChildNode::HatSprite => Some(TextureKind::Hat),
        EntityChildNode::NameLabel => None,
    }
}

/// 原版 loader 表的键 → 本客户端磁盘上的候选路径。
///
/// `res://skins/yellow.svg` → `["res://assets/skins/yellow.ctex", ….png, ….webp, ….svg]`
///
/// 这是**纯字符串换算**（不碰引擎），所以能单测：原版表里那些 `res://<dir>/<name>.svg`
/// 一条都不改，只是末段扩展名按 [`TEXTURE_EXTS`] 逐个试（pck 解出来的是容器格式）。
///
/// ⚠️ 原版那条笔误 `res://hats//no_hat.svg`（双斜杠）**不修**（`src/graphwar_texture_loader.rs`
/// 模块文档 §4）：它进 `has_name` 那条表是第二份 `no_hat`，换算后仍指向同一个文件。
pub fn asset_candidates(assets_root: &str, res_path: &str) -> Vec<String> {
    let rel = res_path.strip_prefix("res://").unwrap_or(res_path);
    // 表里的路径都以 `.svg` 结尾；换成候选扩展名时只取"目录 + 名字"。
    let stem = rel.strip_suffix(".svg").unwrap_or(rel);
    TEXTURE_EXTS
        .iter()
        .map(|ext| format!("{assets_root}/{stem}.{ext}"))
        .collect()
}

/// 默认队伍色：纯红（打包 `u32` 的低字节 = R ⇒ `0x000000ff`）。
///
/// 仅给缺少实体色的探针准备，实机镜像单独读取 team_overview。
pub const DEFAULT_TEAM_COLOR: i64 = 0x0000_00ff;

/// 三层贴图**退回纯色**时用的颜色（RGBA，`0..=1`）。**我方选择**：真贴图在 `client/assets/`，
/// 这里只保证"取不到真贴图时也别是黑块"。
///
/// 顺序与 [`entity_drawer::ENTITY_CHILD_NODES`] 的前三项（皮肤 / 脸 / 帽子）一致。
const LAYER_COLORS: [(f32, f32, f32, f32); 3] = [
    (0.93, 0.76, 0.62, 1.0), // 皮肤
    (1.00, 1.00, 1.00, 1.0), // 脸
    (0.20, 0.32, 0.62, 1.0), // 帽子
];

/// 把 `(r, g, b, a)` 填成 `edge × edge` 的纯色 `ImageTexture`。
///
/// 返回 `Option`：`Image::create_from_data` 与 `ImageTexture::create_from_image` 在引擎侧都可能
/// 返回空（`Image` 长宽非法等），gdext 把这种情况表达成 `Option`，不 panic。
fn solid_texture(edge: i32, rgba: (f32, f32, f32, f32)) -> Option<Gd<Texture2D>> {
    let edge = edge.max(1);
    let bytes_per_pixel = 4usize;
    let pixel_count = (edge as usize) * (edge as usize);

    // 每个像素 4 字节，RGBA8。`Color` 的分量是 f32 的 0..=1，这里乘 255 取整（+0.5 四舍五入）。
    let channel = |v: f32| -> u8 { (v.clamp(0.0, 1.0) * 255.0 + 0.5) as u8 };
    let pixel = [
        channel(rgba.0),
        channel(rgba.1),
        channel(rgba.2),
        channel(rgba.3),
    ];

    let mut data = PackedByteArray::new();
    data.resize(pixel_count * bytes_per_pixel);
    for i in 0..pixel_count {
        for (k, &b) in pixel.iter().enumerate() {
            data[i * bytes_per_pixel + k] = b;
        }
    }

    let image = Image::create_from_data(edge, edge, false, Format::RGBA8, &data)?;
    let texture = ImageTexture::create_from_image(&image)?;
    Some(texture.upcast::<Texture2D>())
}

/// 贴图种类 → 纯色。键是**原版 `GraphwarTextureLoader` 上的方法名**（
/// [`EntityChildNode::texture_method`] 的返回值），不是我们自己编的名字。
fn layer_color(texture_method: &str) -> (f32, f32, f32, f32) {
    // 三个 sprite 已经按 ENTITY_CHILD_NODES 的顺序排好 ⇒ 用序号取色；
    // 万一顺序变了，退化成「第一个颜色」而不是 panic（贴图还在，只是颜色重复）。
    let index = entity_drawer::ENTITY_CHILD_NODES
        .iter()
        .filter(|k| k.is_sprite())
        .position(|k| k.texture_method() == Some(texture_method));
    let index = match index {
        Some(i) if i < LAYER_COLORS.len() => i,
        _ => 0,
    };
    LAYER_COLORS[index]
}

/// 从资产目录里读一张**真贴图**：`res://skins/yellow.svg` → `res://assets/skins/yellow.ctex`。
///
/// 返回 `(实际命中的路径, Gd<Texture2D>)`。下面这些情况都返回 `None`（**都不是错误**，
/// 调用方会退回纯色并记一条"缺什么"）：
///
/// * `assets_root` 空串 ⇒ 这台机器没有 `client/assets/`（`--script` 时常见）；
/// * [`asset_candidates`] 的四个扩展名一个都不在；
/// * `load()` 返回空 / 返回的不是 `Texture2D`（例如同名文件不是纹理）。
///
/// 先 `FileAccess::file_exists` 再 `load`：`load()` 找不到文件时会在引擎里打一条
/// 红字错误，而"没装资产"是**正常状态**（`client/assets/` 是 gitignore 的），不该刷错误。
fn load_asset_texture(assets_root: &str, res_path: &str) -> Option<(String, Gd<Texture2D>)> {
    if assets_root.is_empty() {
        return None;
    }
    for candidate in asset_candidates(assets_root, res_path) {
        let path = GString::from(candidate.as_str());
        if !FileAccess::file_exists(&path) {
            continue;
        }
        let mut loader = ResourceLoader::singleton();
        let Some(resource) = loader.load(&path) else {
            continue;
        };
        if let Ok(texture) = resource.try_cast::<Texture2D>() {
            return Some((candidate, texture));
        }
    }
    None
}

// ---------------------------------------------------------------------------
// 3. 实体显示数据
// ---------------------------------------------------------------------------

/// 供无后端的独立绘制检查传入的显示数据。节点句柄分属 EntityDrawer 的四张表。
struct EntityDisplay {
    /// 活体 ColorInfo 对应的颜色。独立绘制探针可回退到 team_color。
    ring_color: Option<entity_drawer::Color>,
    /// 这个实体的外观（三张贴图的名字）。
    ///
    /// 原版是 `HashMap<i32, String>`（`+0x30`，键 = 实体 id）：`get_entity_skin_sprite`
    /// （x86 `0x4bb6b0`）先按实体 id 从里面取名字，再拿名字去 `GraphwarTextureLoader` 查贴图
    /// ——`cmp -0x20(%r8),%r12d` 比 id、`-0x10/-0x8` 取 `(ptr,len)`，然后 `hash(0x170)`+`0x150` 桶
    /// 就是皮肤表。**观测**
    look: EntityLook,
    /// 棋盘坐标 `(x, y)`。
    board: BoardVec2,
    /// 名字文本（`RichTextLabel::text`）。
    name: GString,
    /// 死亡后过了多少刻；`None` = 还活着。驱动 `entity_drawer::death_alpha`。
    dead_ticks: Option<u32>,
}

// ---------------------------------------------------------------------------
// 3.5  准备圈（`EntityDrawer::draw`，vaddr `0x4b2890`）
// ---------------------------------------------------------------------------
//
// 计算与证据对应关系
//
//   0x4b2e94..0x4b2ee4  A_i = V/120 + {0, 2π/3, 4π/3}      → entity_drawer::segment_angles
//   0x4b34d3..0x4b35ae  H = min(π/6 + (V−map[i])/60, 61.5°) → entity_drawer::half_angle
//   0x4b35ba/0x4b35be   r = f32(pos_radius) × 1.5f32        → entity_drawer::drawn_radius
//   0x4b9a70            r += 0.5、θ ∓ 12°、3 个顶点          → entity_drawer::arrow_head
//   0x4b366c/…/0x4b378a 3 次 `draw_arc`（10 折点 / 0.3 宽 / 关 AA） → entity_drawer::ring_primitives
//
// `EntityDrawer::draw` 在 `0x4b2af8` 调
//    `draw_set_transform(pos = size×0.5, rotation = 0, scale = (mirror ? -k : k, -k))`、
//    `k = size.x/50`（`0x4b2a80 divss [0x1b9fc8]`），**所有** `draw_arc` / `draw_polygon`
//    的实参都在这条变换之下 ⇒ `[rsp+0xb0]/[rsp+0xa8]` 是 `PosInfo` 的 f64 原值（棋盘单位），
//    半径 = `pos_radius × 1.5` 棋盘单位，线宽 `0.3` 也是棋盘单位。见 [`ring_transform`]。
//    （2026-11-26 本轮由指令定死；旧版这里标的是"未知/推断"，做法是逐条预投影成像素。）
// 颜色取士兵所属玩家的 RGB，未命中为不透明黑色。

/// 本地非电脑士兵一次画三段弧，再回跳绘制三个箭头。其他行动士兵只发三段弧。
pub const RING_PRIMITIVES_PER_ENTITY: usize = 6;

/// 棋盘坐标 → **控件像素**：`(size.x/2 + s·k·x, size.y/2 − k·y)`。
///
/// **`draw()` 现在不走这条了**（原版走 `draw_set_transform`，见 [`ring_transform`]）：
/// 本函数是那条变换的**等价形式**，留给单元测试做对拍。
///
/// 直接把 [`entity_drawer::sprite_transform`] 的 `position` 拿来用 ——
/// 这样"环心落在士兵身上"靠的是**同一条**算式，而不是本文件里第二份投影
/// （`tex_width` 只影响 `scale`，不影响 `position`，所以随便传 1）。
///
/// 原版通过 `draw_set_transform` 作用于棋盘坐标。
pub fn ring_center_px(size: BoardVec2, packed: u32, board: BoardVec2) -> BoardVec2 {
    entity_drawer::sprite_transform(size, packed, 1, board.x, board.y).position
}

/// 棋盘单位 → 控件像素的比例 `k = size.x / 50`（与 [`ring_center_px`] 里那个 `k` 同一个）。
///
/// **`draw()` 现在不用它了**（改为让引擎的 `draw_set_transform` 乘这个比例，见
/// [`ring_transform`]）；留着是为了给单元测试/别的消费者做"两条路等价"的对拍。
pub fn ring_canvas_scale(size: BoardVec2) -> f64 {
    (size.x as f32 / entity_drawer::PIXELS_PER_UNIT_DIVISOR) as f64
}

/// `EntityDrawer::draw` 开头那条 `draw_set_transform` 的四个实参
/// `(pos.x, pos.y, scale.x, scale.y)`。**`rotation` 恒 `0.0`**（`xorps xmm2,xmm2`）。
///
/// 指令（x86 `0x4b2af8` 的调用点，槽 `0x9bc018` = `CanvasItem::draw_set_transform`）：
///
/// ```text
/// 4b2a3d  call   get_size()             ; 槽 0x9bb000 ⇒ Control::get_size（w/xmm0、h/xmm1）
/// 4b2a43  movss  [rsp+0xb8],xmm0        ; w
/// 4b2a4c  movss  [rsp+0x68],xmm1        ; h
/// 4b2a5a  call   0x4be6e0               ; get_team_overview ⇒ 四个布尔字节
/// 4b2a80  divss  xmm1,[0x1b9fc8]        ; k = w / 50.0f           （50.0f 与 update_sprite 同一个槽）
/// 4b2a88  movss  xmm3,[0x1ba128]        ; 0.5f
/// 4b2ac0  movss  xmm0,[rsp+0xb8]        ; pos.x = w * 0.5
/// 4b2ac9  mulss  xmm0,xmm3
/// 4b2acd  movss  xmm1,[rsp+0x68]        ; pos.y = h * 0.5
/// 4b2ad3  mulss  xmm1,xmm3
/// 4b2ad7  movss  [rsp+0x68],xmm1
/// 4b2aea  lea    rdi,[rsp+0x78]
/// 4b2aef  xorps  xmm2,xmm2              ; rotation = 0.0
/// 4b2af2  movss  xmm1,[rsp+0x68]
/// 4b2af8  call   *[0x9bc018]            ; draw_set_transform(pos, rot=0, scale=(xmm3, xmm4))
/// ```
///
/// `scale` 的两个分量：`xmm4 = -k` 恒定；`xmm3` = 镜像判据（`get_team_overview` 的
/// `(c&0x101)==0x100`）选 `-k` 还是 `±k` —— 与 [`entity_drawer::team_mirror`] 同一条判据
/// （`0x4b2a9a`–`0x4b2ae7` 与 `0x4b9892`–`0x4b98c7` 逐条同型）。⇒ **y 永远取负**。
///
/// ⇒ **由此定死一条此前标"未知"的事**：`EntityDrawer::draw` 里 `draw_arc` / `draw_polygon`
/// 收到的坐标**是棋盘单位**（`-25..25` / `PosInfo` 的 f64 原值），不是像素；投影由这条变换做。
/// **观测（逐条指令 + 常量槽）**
pub fn ring_transform(size: Vector2, packed: u32) -> (f32, f32, f32, f32) {
    let k = size.x / entity_drawer::PIXELS_PER_UNIT_DIVISOR as f32;
    let flip = entity_drawer::team_mirror(packed);
    let sx = if flip { -k } else { k };
    (size.x * 0.5, size.y * 0.5, sx, -k)
}

/// 把纯逻辑的 [`entity_drawer::Color`]（RGBA 四个 f32）搬成 Godot 的 `Color`。
fn color_of(c: entity_drawer::Color) -> Color {
    Color::from_rgba(c.r, c.g, c.b, c.a)
}

/// 一具士兵的「准备态」输入 = 原版 `draw` 从两张哈希表里读到的东西。
///
/// 字段与 `docs/140` §2 的栈槽一一对应：`board` = `[rsp+0xb0]/[rsp+0xa8]`、
/// `pos_radius` = `[rsp+0x90] → [rsp+0x60]`、`v` = `0x4b2e10` 的返回值、
/// `base` = `map[i]`（`0x4b3586` 的 `subsd`）。
///
/// **原版是 `HashMap<i32, …>`**；这里用 `BTreeMap`（遍历顺序稳定，断言可复现）。
#[derive(Clone, Copy, Debug)]
struct PrepRing {
    /// 棋盘坐标 `(x, y)`（与 [`EntityDrawer::spawn_entity`] 同口径）。
    board: BoardVec2,
    /// `PosInfo` 的第 3 个 f64 —— **未标定的半径量**（乘 1.5 才是画出来的半径）。
    pos_radius: f64,
    /// 驱动张开/闭合的时间量 `V`（`0x4b2e10 call 0x519530` 的返回值）。
    v: f64,
    /// 哈希表里该士兵的起始量；`None` ⇒ `H` 恒 `π/6`（`0x4b34e6 je 0x4b35b4`）。
    base: Option<f64>,
}

/// 门控用的两份真 manager（任务 46）——原版 `draw` 每帧 `get_module` 取回来的那两个。
///
/// ```text
/// 0x4b3199  call 0x454950   ; GraphwarLifeManager::get_alive(id)   ← 门 1
/// 0x4b319e  mov  r14d, eax  ;        状态字节（1 活 / 0 死 / 2 查不到）
/// 0x4b31ac  call 0x462b50   ; GraphwarTurnManager::is_on_turn(id)  ← 门 2
/// 0x4b31b1  mov  ebx, eax   ;        bool
/// 0x4b32e2  test r14b, r14b ; je 跳过   ⇒ 门 1：**整字节非零**才算过（2 也算过）
/// 0x4b34c3  test bl, bl     ; je 跳过   ⇒ 门 2
/// ```
///
/// **我方接线**：原版在 `draw` 里 `[root+0x1668] → backend+0x238 → get_module`（x86
/// `0x46c2c0` Life / `0x46b740` Turn）；本层没有那条对象图，改由 [`EntityDrawer::gate_attach`]
/// 从 `_scaffold::root_wiring::KernelBus` 的容器里**按类型取回**（仍是同一次 `get_module`），
/// 缓存成本字段。**拿不到 ⇒ `None` ⇒ 回落 `prep`**（`docs/16` §48）。
#[derive(Clone)]
struct GateManagers {
    /// `GraphwarLifeManager`（⇔ [`LifeState`]）。
    life: Rc<RefCell<LifeState>>,
    /// `GraphwarTurnManager`（⇔ [`TurnManager`]）。
    turn: Rc<RefCell<TurnManager>>,
}

impl GateManagers {
    /// 两个门同时为真才画（原版 `0x4b32e2` 与 `0x4b34c3` 两处 `je` 跳过）。
    ///
    /// 门 1 用 [`is_drawable_alive_byte`]（**整字节非零**，不是 `& 1`）；
    /// 门 2 用 [`TurnManager::is_on_turn`]（`0x462b50`）。id 域：位置表的键是 `u32`，
    /// 越界（`i64` 负数 / 超过 `u32`）⇒ 两个门都查不到 ⇒ 不画。
    fn passes(&self, entity_id: i64) -> bool {
        let Ok(id) = u32::try_from(entity_id) else {
            return false;
        };
        if !is_drawable_alive_byte(self.life.borrow().get_alive(id)) {
            return false;
        }
        self.turn.borrow().is_on_turn(entity_id)
    }
}

/// 一次 `draw_arc` 的实参 —— **已经转成 f32**（= 引擎真正收到的数），留给验收脚本对拍。
///
/// 槽位顺序照 `CanvasItem::draw_arc(center, radius, start_angle, end_angle, point_count,
/// color, width, antialiased)`；这正是 x86 包装 `0x8abca0` 的形参表：
/// `xmm0,xmm1 = center` / `xmm2 = radius` / `xmm3 = start` / `xmm4 = end` /
/// `esi = point_count` / `rdx = &Color` / `xmm5 = width` / `ecx = antialiased`。
/// **观测**（`docs/140` §2.2）
#[derive(Clone, Copy, Debug)]
struct ArcRecord {
    center: (f32, f32),
    radius: f32,
    start_angle: f32,
    end_angle: f32,
    point_count: i32,
    width: f32,
    antialiased: bool,
    color: (f32, f32, f32, f32),
}

// ---------------------------------------------------------------------------
// 4. 类本体（注册 + 虚方法 + 属性 + 方法）
// ---------------------------------------------------------------------------

/// `EntityDrawer`：给每个实体建 3 个 `Sprite2D` + 1 个 `RichTextLabel` 的 `Control`。
///
/// 子节点顺序**直接取** [`entity_drawer::ENTITY_CHILD_NODES`]（皮肤 / 脸 / 帽子 / 名字），
/// 即原版 `process` 里首次取用它们的顺序 —— 这个顺序同时是叠放顺序（`add_child` 的先后）。
#[derive(GodotClass)]
#[class(base = Control)]
#[repr(C)]
pub struct EntityDrawer {
    base: Base<Control>,
    // 0x4b34d3 从 +0x18 的表取长度。值为首次观察到不在 pending_fire 时的时钟。
    closing_ticks: HashMap<u32, f64>,
    // 0x4bb6b0 / 0x4bb0a0 / 0x4b9e70 / 0x4ba4a0 各查一张表。
    sprites: [HashMap<u32, Gd<Sprite2D>>; 3],
    name_labels: HashMap<u32, Gd<RichTextLabel>>,
    pub(crate) kernel_dirty: bool,

    backend: Option<std::rc::Weak<RefCell<crate::graphwar_backend::GraphwarBackend>>>,
    show_names: bool,

    /// 打包队伍色（低字节 = R）。默认 [`DEFAULT_TEAM_COLOR`]。
    ///
    /// 单独预览未绑定实体颜色时使用。
    #[export]
    team_color: i64,

    /// 0x4be6e0 四个布尔字节。镜像与逐实体的 RGB 分别读取。
    #[export]
    team_overview: i64,

    /// **兜底**纯色贴图的边长（像素）。
    #[export]
    texture_size: i64,

    /// 资产根目录（`res://`）。默认 [`DEFAULT_ASSETS_ROOT`]。
    ///
    /// **这是我方接线**：原版没有这个属性——贴图由 `GraphwarRootNode` 构造的那一个
    /// `GraphwarTextureLoader` 统一加载（`INode::init`，arm64 `0x39a44c`）。
    /// 独立预览把根目录设为空串时模拟机器缺少 `client/assets/`，
    /// 验收脚本用这一手**在任何机器上**都能断言退化分支。
    #[export]
    assets_root: GString,

    /// 独立节点选择从插入的位置表或 prep 中取坐标。
    #[export]
    pos_table_enabled: bool,

    /// 独立节点选择是否使用 gate_attach 取回的生命与回合管理器。
    #[export]
    gate_query_enabled: bool,

    /// 独立绘制检查开关。实机从本地玩家表和电脑玩家表判断箭头归属。
    #[export]
    show_ring_arrows: bool,

    /// 无后端时的显示输入，不持有节点。
    entities: BTreeMap<i64, EntityDisplay>,

    /// `GraphwarTextureLoader` 的三张表：名字 → `res://skins|faces|hats/*.svg`。
    ///
    /// 纯逻辑（表的内容、getter 的命中/未命中语义）在 `src/graphwar_texture_loader.rs`，
    /// 本文件**不复制**那张 119 条的表，只把 getter 查出来的路径交给引擎去 `load`。
    loader: GraphwarTextureLoader,

    /// 贴图缓存：`(种类, 名字)` → `Gd<Texture2D>`（**每个类实例一份**）。
    ///
    /// 原版是 loader 里的三张 `HashMap<String, Gd<Texture2D>>`（全二进制共享一份，挂在
    /// `GraphwarRootNode +0x16a0` 的 `Rc<RefCell<…>>` 里）。独立预览的键多带一个
    /// 「种类」——因为同一个名字（`no_face` / `bot_0` 这种）在 skins 与 faces 两张表里都有，
    /// 光用名字会串表。实机直接使用共享加载器。
    textures: BTreeMap<(u8, String), Gd<Texture2D>>,

    /// 从磁盘加载成功的贴图数（观测点：验收脚本拿它区分"真贴图"与"纯色兜底"）。
    loaded_textures: i64,
    /// 退化成纯色的贴图数（观测点）。
    fallback_textures: i64,
    /// 缺哪些资产（`"skins/yellow"` 这种，去重、保序；`push_warning` 也用它）。
    missing_assets: Vec<String>,

    /// 独立节点显式传入的实体坐标和动画时间。
    prep: BTreeMap<i64, PrepRing>,

    /// 无后端的独立检查使用自己的位置管理器，实机通过模块容器取当前对局的实例。
    pos_manager: Rc<RefCell<GraphwarPlanePosManager>>,

    /// 独立节点的生命与回合管理器。
    gate_managers: Option<GateManagers>,

    /// 最近一次 `_draw` 的门数据源：`"managers"`（真查询）或 `"prep"`（近似/代偿）。
    gate_source: &'static str,
    /// 累计"用真查询判过的 id"次数（观测点：证明门真的走了 manager，不是 `prep`）。
    gate_queried: i64,

    /// 最近一次 `_draw` **实际画出来的实体 id**，按发出顺序（观测点：排序有没有生效）。
    last_drawn_ids: Vec<i64>,

    /// `_draw` 被引擎调用过几次（观测点）。
    draw_calls: i64,
    /// 累计发出的 `draw_arc` 条数（观测点）。
    arc_total: i64,
    /// 累计发出的 `draw_polygon` 个数（观测点）。
    polygon_total: i64,
    /// 最近一次 `_draw` 发出的弧实参（**引擎真正收到的 f32 值**，单位 = **棋盘单位**
    /// —— 因为原版把投影交给 `draw_set_transform`，见 [`ring_transform`]）。
    last_arcs: Vec<ArcRecord>,
    /// 最近一次 `_draw` 发出的箭头顶点（同样是**棋盘单位**）。
    last_polys: Vec<Vec<Vector2>>,
    /// 最近一次 `_draw` 用的 `draw_set_transform` 实参：`[pos.x, pos.y, scale.x, scale.y]`
    /// （`rotation` 恒 0，所以不记）。**引擎真正收到的那四个 f32**。
    last_transform: [f64; 4],

    /// `_ready` 被调用过几次（观测点）。
    ready_calls: i64,
    /// `_process` 被调用过几次（观测点）。
    process_calls: i64,
    /// `on_resized` 被调用过几次（观测点）。
    resized_calls: i64,

    // ---- 内核事件通道（任务 42，§46）----
    /// 真的订上去几条（原版 `ready` 里那 6 条；`0` = 还没调 `kernel_subscribe`）。
    kernel_subscriptions: i64,
    /// `kernel_pump()` 被调过几次。
    kernel_pumps: i64,
    /// 累计投递给本类的订阅事件条数。
    kernel_events: i64,
    /// 累计"脏了 → 回表里拉"的次数。
    kernel_pulls: i64,
    /// 累计从位置表拉到的条目数。
    kernel_pulled: i64,
    /// 累计因为外观表变了而重贴图的实体数。
    kernel_graphics_applied: i64,
    /// 最近投递的事件判别值（最多留 64 条）。
    kernel_last_tags: Vec<i64>,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use std::mem::{offset_of, size_of};
    // 原版 Base<Control> 24 B。与 EffectDrawer 一样，调试绑定可多 8 B 初始化跟踪。
    let base = size_of::<Base<Control>>();
    assert!(matches!(base, 24 | 32));
    assert!(offset_of!(EntityDrawer, closing_ticks) == base);
    assert!(offset_of!(EntityDrawer, sprites) == base + 0x30);
    assert!(offset_of!(EntityDrawer, name_labels) == base + 0xc0);
    assert!(offset_of!(EntityDrawer, kernel_dirty) == base + 0xf0);
};

#[godot_api]
impl IControl for EntityDrawer {
    fn init(base: Base<Control>) -> Self {
        Self {
            base,
            closing_ticks: HashMap::new(),
            sprites: Default::default(),
            name_labels: HashMap::new(),
            kernel_dirty: false,
            backend: None,
            show_names: true,
            team_color: DEFAULT_TEAM_COLOR,
            team_overview: 0,
            texture_size: DEFAULT_TEXTURE_SIZE as i64,
            assets_root: GString::from(DEFAULT_ASSETS_ROOT),
            pos_table_enabled: true,
            gate_query_enabled: true,
            // 原版箭头与弧各有各的门（见字段文档）；默认发箭头 = 与上一轮行为逐字相同。
            show_ring_arrows: true,
            entities: BTreeMap::new(),
            // 独立预览使用。实机共用根节点加载器（arm64 0x39a44c）。
            loader: GraphwarTextureLoader::new(),
            textures: BTreeMap::new(),
            loaded_textures: 0,
            fallback_textures: 0,
            missing_assets: Vec::new(),
            prep: BTreeMap::new(),
            // 位置表：原版从模块容器取回（`0x4b2b28`），本类自己持一份（见字段文档）。
            // 事件队列是原版 `new` 的第二个实参（`Rc<RefCell<GraphwarEventQueue>>`）。
            pos_manager: GraphwarPlanePosManager::with_queue(Rc::new(RefCell::new(
                GraphwarEventQueue::new(),
            ))),
            // 门控 manager 一开始**拿不到**：原版由节点层 `get_module` 取回（见字段文档），
            // 本层要等 `gate_attach()` 从 KernelBus 的容器里取 ⇒ 默认回落 `prep`。
            gate_managers: None,
            gate_source: "prep",
            gate_queried: 0,
            last_drawn_ids: Vec::new(),
            draw_calls: 0,
            arc_total: 0,
            polygon_total: 0,
            last_arcs: Vec::new(),
            last_polys: Vec::new(),
            last_transform: [0.0; 4],
            ready_calls: 0,
            process_calls: 0,
            resized_calls: 0,
            kernel_subscriptions: 0,
            kernel_pumps: 0,
            kernel_events: 0,
            kernel_pulls: 0,
            kernel_pulled: 0,
            kernel_graphics_applied: 0,
            kernel_last_tags: Vec::new(),
        }
    }

    /// `_ready`：原版在这里连 `resized` 信号（[`entity_drawer::RESIZED_SIGNAL`] →
    /// [`entity_drawer::RESIZED_HANDLER`]）并订 6 个后端事件（[`entity_drawer::READY_EVENTS`]）。
    ///
    /// Linux 0x4b41be 先标记待刷新，随后注册六个独立捕获。
    ///
    /// 这里**没有** `set_process(true)`，两条理由：
    ///
    /// * 原版 `ready` 的证据里没有这一句（`entity_drawer::READY_EVENTS` 之后写的是 `+0x108` 那个 bool）；
    /// * **实测不需要**——把这一句删掉重编，`process_call_count` 照样是 2（Godot 4.7 对
    ///   "实现了 `_process` 虚方法"的扩展类会自动开；D 档：**观测**）。
    fn ready(&mut self) {
        self.ready_calls += 1;

        // `Callable::from_object_method(self, "on_resized")` 的 gdext 写法：
        // 先拿一个 `Gd<Self>`，再造指向自己方法的 Callable。
        let myself = self.to_gd();
        let callable = myself.callable(entity_drawer::RESIZED_HANDLER);
        let err = self
            .base_mut()
            .connect(entity_drawer::RESIZED_SIGNAL, &callable);
        if err != godot::global::Error::OK {
            // 连不上不是致命错（`resized` 只影响"窗口变大后重摆"，`process` 每帧也会摆）。
            godot_warn!("EntityDrawer::ready 连接 resized 失败: {err:?}");
        }
        self.kernel_dirty = true;
        let Some(root) = self.scene_root() else { return };
        let backend = root.bind().backend.clone();
        self.backend = Some(Rc::downgrade(&backend));
        let mut backend = backend.borrow_mut();
        for event in entity_drawer::READY_EVENTS {
            // 0x95e318..0x95e3e0。每份捕获独立，六个 +32 槽都指向 0x4b4990。
            let mut drawer = self.to_gd();
            backend.subscribe_to_event(event, move |_| {
                drawer.bind_mut().kernel_dirty = true;
            });
            self.kernel_subscriptions += 1;
        }
    }

    /// 原版 `0x4b4b60` 对脏帧更新三层，死亡标签在非脏帧也要继续淡出。
    ///
    /// 末尾那句 `queue_redraw()` 是**准备圈**要的：`_draw` 只在引擎认为"这块画布脏了"时才来，
    /// 而准备圈的驱动量 `V` 每帧都在变（原版 `draw` 也是每帧重算角度）。
    /// 子节点（sprite / 标签）不受影响：它们自己有自己的 `NOTIFICATION_DRAW`。
    fn process(&mut self, _delta: f64) {
        self.process_calls += 1;
        if let Some(backend) = self.backend.as_ref() {
            let Some(backend) = backend.upgrade() else { return };
            let backend = backend.borrow();
            let Some(client) = backend.client.as_ref() else { return };
            let Some(root) = self.scene_root() else { return };
            let loader = root.bind().texture_loader();
            self.show_names = root.bind().play_screen_show_names();
            self.layout_live_entities(client, &loader.borrow());
        } else {
            self.layout_entities(true);
            self.kernel_dirty = false;
        }
        self.base_mut().queue_redraw();
    }

    /// `0x4b2890` 取当前客户端的管理器，三段弧在前，本地非电脑士兵的箭头在后。
    /// 无后端时保留 `prep` 供独立节点检查。
    fn draw(&mut self) {
        self.draw_calls += 1;
        let size = self.base().get_size();
        let mut packed = self.team_overview as u32;
        let rings = if let Some(backend) = self.backend.as_ref() {
            let Some(backend) = backend.upgrade() else {
                return;
            };
            let backend = backend.borrow();
            let Some(client) = backend.client.as_ref() else {
                self.last_drawn_ids.clear();
                self.last_arcs.clear();
                self.last_polys.clear();
                return;
            };
            packed =
                crate::graphwar_draw_util::GraphwarDrawUtil::get_team_overview(Some(client)).packed();
            self.live_rings(client, size, packed)
        } else {
            // 独立控件预览与探针保留显式输入。
            let fallback = entity_drawer::Color::from_packed_rgb(self.team_color as u32);
            self.rings_for_frame()
                .into_iter()
                .map(|(id, prep)| {
                    let color = self
                        .entities
                        .get(&id)
                        .and_then(|e| e.ring_color)
                        .unwrap_or(fallback);
                    let input = entity_drawer::EntityRingInput {
                        center: prep.board,
                        pos_radius: prep.pos_radius,
                        v: prep.v,
                        base: prep.base,
                        color,
                    };
                    (id, input, self.show_ring_arrows)
                })
                .collect()
        };

        let (tx, ty, sx, sy) = ring_transform(size, packed);
        self.last_transform = [tx as f64, ty as f64, sx as f64, sy as f64];
        self.base_mut()
            .draw_set_transform_ex(Vector2::new(tx, ty))
            .rotation(0.0)
            .scale(Vector2::new(sx, sy))
            .done();
        self.last_arcs.clear();
        self.last_polys.clear();
        self.last_drawn_ids.clear();
        for (id, input, arrows) in rings {
            self.last_drawn_ids.push(id);
            // 0x4b366c / 0x4b36fd / 0x4b378a，三个弧之后才查本地玩家与电脑玩家。
            for primitive in entity_drawer::ring_primitives(input) {
                let entity_drawer::Primitive::Arc {
                    center,
                    radius,
                    start_angle,
                    end_angle,
                    point_count,
                    color,
                    width,
                    antialiased,
                } = primitive
                else {
                    continue;
                };
                let arc = ArcRecord {
                    center: (center.x as f32, center.y as f32),
                    radius: radius as f32,
                    start_angle: start_angle as f32,
                    end_angle: end_angle as f32,
                    point_count: point_count as i32,
                    width: width as f32,
                    antialiased,
                    color: (color.r, color.g, color.b, color.a),
                };
                self.base_mut()
                    .draw_arc_ex(
                        Vector2::new(arc.center.0, arc.center.1),
                        arc.radius,
                        arc.start_angle,
                        arc.end_angle,
                        arc.point_count,
                        color_of(color),
                    )
                    .width(arc.width)
                    .antialiased(arc.antialiased)
                    .done();
                self.last_arcs.push(arc);
            }
            if arrows {
                // 0x4b3083，箭头的半径乘法用 f64，弧的乘法用 f32。
                let r = input.pos_radius * entity_drawer::RADIUS_SCALE;
                for angle in entity_drawer::segment_angles(input.v) {
                    self.draw_offset_triangle(input.center, r, angle, input.color);
                }
            }
        }
        self.arc_total += self.last_arcs.len() as i64;
        self.polygon_total += self.last_polys.len() as i64;
    }
}

impl EntityDrawer {
    fn scene_root(&self) -> Option<Gd<GraphwarRootNode>> {
        use crate::graphwar_nodes::GraphwarNodes;

        let node = self.to_gd().upcast::<godot::classes::Node>();
        // 实机平面来自原版场景，独立绘制探针和动态预览保留手动输入。
        node.get_parent()?.get_owner()?;
        GraphwarNodes::get_node_by_name::<GraphwarRootNode>(node.clone(), "GraphwarRootNode")
            .filter(|root| root.is_ancestor_of(&node))
    }

    /// Linux 0x4b4f24 / 0x4b5004。从位置管理器的键集逐个读位置。
    /// 清理在布局之后，且不受脏标志、死亡状态、外观和士兵归属影响。
    fn layout_live_entities(&mut self, client: &GraphwarGameClient, loader: &GodotTextureLoader) {
        use crate::graphwar_tick_handler::GraphwarTickHandler;

        let positions = client.get_module::<GraphwarPlanePosManager>();
        let life = client.get_module::<LifeState>();
        let tick = client.get_module::<GraphwarTickHandler>().borrow().current_tick();
        self.team_overview = i64::from(
            crate::graphwar_draw_util::GraphwarDrawUtil::get_team_overview(Some(client)).packed(),
        );
        let positions = positions.borrow();
        let life = life.borrow();
        for id in positions.get_all_positions() {
            let Some(pos) = positions.get_position(id) else { continue };
            let dead_ticks = (!is_drawable_alive_byte(life.get_alive(id))).then(|| {
                life.get_death_tick(id)
                    .map(|start| tick.saturating_sub(start))
                    .unwrap_or(entity_drawer::DEATH_FADE_TICKS)
            });
            self.layout_entity(
                i64::from(id),
                BoardVec2::new(pos[0], pos[1]),
                dead_ticks,
                self.kernel_dirty,
                Some((client, loader)),
            );
        }
        // 0x4b5409 清标志。0x4b5446 再取位置模块，第一次借用仍存活。
        self.kernel_dirty = false;
        let positions = client.get_module::<GraphwarPlanePosManager>();
        let positions = positions.borrow();
        for table in &mut self.sprites {
            Self::remove_sprites_from_hashmap(table, &positions);
        }
        Self::remove_labels_from_hashmap(&mut self.name_labels, &positions);
    }

    /// 0x4b548c / 0x4b5498 / 0x4b54a7 → 0x444570。见 macos_retain.tsv。
    fn remove_sprites_from_hashmap(
        sprites: &mut HashMap<u32, Gd<Sprite2D>>,
        positions: &GraphwarPlanePosManager,
    ) {
        sprites.retain(|&id, sprite| {
            if positions.get_position(id).is_some() {
                return true;
            }
            sprite.queue_free();
            false
        });
    }

    /// 0x4b54b6 → 0x444380。死亡淡出的标签也保留到位置退出。
    fn remove_labels_from_hashmap(
        labels: &mut HashMap<u32, Gd<RichTextLabel>>,
        positions: &GraphwarPlanePosManager,
    ) {
        labels.retain(|&id, label| {
            if positions.get_position(id).is_some() {
                return true;
            }
            label.queue_free();
            false
        });
    }

    /// 根节点断开客户端时，位置管理器也已脱离场景。
    pub(crate) fn clear_live_nodes(&mut self) {
        for table in &mut self.sprites {
            for (_, mut sprite) in table.drain() {
                sprite.queue_free();
            }
        }
        for (_, mut label) in self.name_labels.drain() {
            label.queue_free();
        }
        self.kernel_dirty = true;
    }

    fn live_rings(
        &mut self,
        client: &crate::graphwar_game_client::GraphwarGameClient,
        size: Vector2,
        team_overview: u32,
    ) -> Vec<(i64, entity_drawer::EntityRingInput, bool)> {
        use crate::graphwar_color_manager::GraphwarColorManager;
        use crate::graphwar_computer_player_manager::ComputerPlayers;
        use crate::graphwar_game_state_manager::GraphwarGameStateManager;
        use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
        use crate::graphwar_soldier_manager::SoldierTable;
        use crate::graphwar_tick_handler::GraphwarTickHandler;
        use crate::graphwar_turn_manager::GraphwarTurnManager;

        let modules = client.modules.borrow();
        let pos = modules.get_module::<GraphwarPlanePosManager>().unwrap();
        let life = modules.get_module::<LifeState>().unwrap();
        let turns = modules.get_module::<GraphwarTurnManager>().unwrap();
        let local = modules.get_module::<GraphwarLocalPlayerManager>().unwrap();
        let bots = modules.get_module::<ComputerPlayers>().unwrap();
        let soldiers = modules.get_module::<SoldierTable>().unwrap();
        let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
        let colors = modules.get_module::<GraphwarColorManager>().unwrap();
        let tick = modules.get_module::<GraphwarTickHandler>().unwrap();
        drop(modules);
        let local = local.borrow();
        let bots = bots.borrow();
        let ai: Vec<_> = local
            .player_ids
            .iter()
            .copied()
            .filter(|&id| bots.is_computer_player(id))
            .collect();
        let ctx = entity_drawer::EntityDrawContext {
            size: BoardVec2::new(size.x as f64, size.y as f64),
            team_overview,
            pos_mgr: &pos.borrow(),
            life: &life.borrow(),
            turns: &turns.borrow(),
            soldiers: &soldiers.borrow(),
            colors: &colors.borrow(),
            local_players: &local.player_ids,
            ai_players: &ai,
            pending_fire: &gsm.borrow().pending_fire,
            tick_handler: &tick.borrow(),
        };
        ctx.rings(&mut self.closing_ticks)
            .into_iter()
            .map(|(id, ring, local)| (i64::from(id), ring, local))
            .collect()
    }

    /// `EntityDrawer::update_sprite`（x86 `0x4b9530` / arm64 `0x4bf418`，632 B）。
    ///
    /// 从绘制控件取尺寸，按原版顺序写回精灵。复活时必须显式恢复可见性。
    fn update_sprite(&self, sprite: &mut Gd<Sprite2D>, board: BoardVec2) {
        let size = self.base().get_size();
        let tex_width = sprite
            .get_texture()
            .map(|t| t.get_width().max(1) as u32)
            .unwrap_or(1);
        let transform = entity_drawer::sprite_transform(
            BoardVec2::new(size.x as f64, size.y as f64),
            self.team_overview as u32,
            tex_width,
            board.x,
            board.y,
        );
        sprite.set_scale(Vector2::new(
            transform.scale.x as f32,
            transform.scale.y as f32,
        ));
        sprite.set_position(Vector2::new(
            transform.position.x as f32,
            transform.position.y as f32,
        ));
        sprite.set_visible(true);
        sprite.set_flip_h(transform.flip_h);
    }

    /// `EntityDrawer::update_name_label`（Linux **`0x4b9810`** / arm64 `0x4bf690`，496 B）
    ///
    /// 把名字标签摆到士兵头上（越界就翻到下方）并给不透明度。
    ///
    /// 指令锚（x86-64 Linux，算术部分见 [`entity_drawer::name_label_layout`] 的长注释）：
    ///  * `0x4b9834 mov rsi,rdi` + `0x4b983c call 0x4b1800` ⇒ `Gd::upcast`（拿 `Control::get_size`）
    ///  * `0x4b985d call *[0x9bb000] -> 0x8925f0` ⇒ `Control::get_size`（= 本控件的 `size`）
    ///  * `0x4b987d divss xmm0,[0x1b9fc8]` ⇒ `k = size.x / 50.0f32`（`0x1b9fc8` = `50.0f32`）
    ///  * `0x4b988d call 0x4be6e0` + `0x4b9892 test eax,0x10000` / `0x4b989a cmp eax,0x1000000`
    ///    ⇒ 本地阵营和行动状态决定镜像（[`entity_drawer::team_mirror_sign`] 判据）
    ///  * `0x4b990a call *[0x9bc080] -> 0x891640` ⇒ 标签的 `Control::get_minimum_size`
    ///  * `0x4b98b0 xorps xmm0,[0x19e880]`（符号位掩膜）⇒ 镜像时 x 取反
    ///  * 0x4b99fe / 0x4b9a23 / 0x4b9a41 依次写 modulate、position、visible。
    fn update_name_label(&self, label: &mut Gd<RichTextLabel>, board: BoardVec2, alpha: f64) {
        let size = self.base().get_size();
        let min_size = label.get_minimum_size();
        let layout = entity_drawer::name_label_layout(
            BoardVec2::new(size.x as f64, size.y as f64),
            BoardVec2::new(min_size.x as f64, min_size.y as f64),
            self.team_overview as u32,
            board.x,
            board.y,
            alpha,
        );
        label.set_modulate(color_of(layout.modulate));
        label.set_position(Vector2::new(
            layout.position.x as f32,
            layout.position.y as f32,
        ));
        label.set_visible(true);
    }

    /// `EntityDrawer::draw_offset_triangle`（Linux **`0x4b9a70`** / arm64 `0x4bf880`，816 B）
    ///
    /// 一次 `draw_polygon` 调用的全部实参：3 个顶点（[`entity_drawer::arrow_head`]）+ **同一个颜色 3 份**。
    ///
    /// 指令锚（x86-64 Linux，几何见 [`entity_drawer::offset_triangle`] 的注释）：
    ///  * `0x4b9a7d mov r14,rsi` ⇒ 第 2 个整数参 = `&Color`（16 B）
    ///  * `0x4b9ab2 movaps xmm0,xmm3` + `0x4b9ab5 call *[0x9bbed0]` ⇒ 对**角度**调 sincos
    ///  * `0x4b9ab8 movsd xmm0,[0x19fb68]` + `0x4b9ac0 addsd xmm0,[rsp+0x68]` ⇒ `θ + 0.20943951023931953`（+12°）
    ///  * `0x4b9b5c addsd`（槽 `0x19f6d0` = `0.5`）⇒ 外沿 `r + 0.5`
    ///  * `0x4b9c19/0x4b9c3c/0x4b9c5c movupd xmm0,[r14]` ⇒ 三次 push 同一个颜色
    ///  * `0x4b9d2f lea rdx,[0x1c2bad]`（'draw_polygon'）+ `0x4b9d41 mov ecx,0xc` ⇒ `Object::call("draw_polygon", …)`
    ///
    fn draw_offset_triangle(
        &mut self,
        center: BoardVec2,
        r: f64,
        theta: f64,
        color: entity_drawer::Color,
    ) {
        let points =
            entity_drawer::arrow_head(center, r, theta).map(|p| Vector2::new(p.x as f32, p.y as f32));
        let vertices = PackedVector2Array::from(&points[..]);
        let colors = PackedColorArray::from(&[color_of(color); 3][..]);
        self.base_mut().draw_polygon(&vertices, &colors);
        self.last_polys.push(points.to_vec());
    }
}

#[godot_api]
impl EntityDrawer {
    /// 给一个实体建 **4 个子节点**（3 个 `Sprite2D` + 1 个 `RichTextLabel`）并摆好位置。
    ///
    /// 幂等：同一个 `id` 再调一次不会重复建节点（原版也是"懒建 + 复用"，见
    /// `entity_drawer::get_entity_*_sprite`），只会用新的坐标重摆。
    ///
    /// 返回：这个实体现在有**几个子节点**（恒 `4`，即 `ENTITY_CHILD_NODES.len()`）。
    #[func]
    fn spawn_entity(&mut self, id: i64, x: f64, y: f64) -> i64 {
        if u32::try_from(id).is_err() {
            return 0;
        }
        let board = BoardVec2::new(x, y);
        self.entities
            .entry(id)
            .and_modify(|existing| existing.board = board)
            .or_insert_with(|| EntityDisplay {
                ring_color: None,
                look: EntityLook::default_look(),
                board,
                name: GString::new(),
                dead_ticks: None,
            });
        self.relayout();
        4
    }

    /// 移除三张精灵表和标签表中存在的句柄。原版 retain 逐 id 查询位置
    /// （0x444468、0x444658 → 0x3c62b0），queue_free 在帧末释放节点。
    #[func]
    fn remove_entity(&mut self, id: i64) -> bool {
        let Ok(key) = u32::try_from(id) else {
            return false;
        };
        if self.entities.remove(&id).is_none() {
            return false;
        }
        for table in &mut self.sprites {
            if let Some(mut sprite) = table.remove(&key) {
                sprite.queue_free();
            }
        }
        if let Some(mut label) = self.name_labels.remove(&key) {
            label.queue_free();
        }
        if self.prep.remove(&id).is_some() {
            self.base_mut().queue_redraw();
        }
        true
    }

    /// 当前持有几个实体。
    #[func]
    fn entity_count(&self) -> i64 {
        if let Some(backend) = self.backend.as_ref().and_then(|weak| weak.upgrade()) {
            return backend.borrow().client.as_ref().map_or(0, |client| {
                client.get_module::<GraphwarPlanePosManager>().borrow().get_all_positions().len() as i64
            });
        }
        self.entities.len() as i64
    }

    /// 手动跑一遍「把每个实体的 4 个子节点摆到该在的地方」。
    ///
    /// 每帧 `process` 已经会跑一次；这个方法是给两种场景用的：
    /// 节点还没进树（`process` 不会来）、以及验收脚本要在"刚 spawn 完"的同一帧里断言。
    #[func]
    fn relayout(&mut self) {
        self.layout_entities(true);
    }

    fn layout_entities(&mut self, dirty: bool) {
        if self.backend.is_some() {
            self.kernel_dirty = dirty;
        }
        // 独立检查可经 pos_info 注入位置。实机由 layout_live_entities 读取位置表。
        let table = if self.backend.is_none() && self.pos_table_enabled {
            self.pos_manager.borrow().positions_sorted()
        } else {
            Vec::new()
        };
        let ids: Vec<_> = self.entities.keys().copied().collect();
        for id in ids {
            let entity = &self.entities[&id];
            let board = table
                .iter()
                .find(|(key, _)| i64::from(*key) == id)
                .map(|(_, pos)| BoardVec2::new(pos[0], pos[1]))
                .unwrap_or(entity.board);
            self.layout_entity(id, board, entity.dead_ticks, dirty, None);
        }
    }

    fn layout_entity(
        &mut self,
        id: i64,
        board: BoardVec2,
        dead_ticks: Option<u32>,
        dirty: bool,
        live: Option<(&GraphwarGameClient, &GodotTextureLoader)>,
    ) {
        if dirty {
            // 0x4b503b..0x4b52c3。死亡只隐藏已有图层，缓存到实体离开位置表才释放。
            let sprites = [
                self.get_entity_skin_sprite(id, live),
                self.get_entity_face_sprite(id, live),
                self.get_entity_hat_sprite(id, live),
            ];
            for mut sprite in sprites.into_iter().flatten() {
                if dead_ticks.is_some() {
                    sprite.set_visible(false);
                } else {
                    self.update_sprite(&mut sprite, board);
                }
            }
        }
        if !dirty && dead_ticks.is_none() {
            return;
        }
        let Some(mut label) = self.get_entity_name_label(id) else {
            return;
        };
        match dead_ticks {
            Some(t) if t < entity_drawer::DEATH_FADE_TICKS => {
                self.update_name_label(&mut label, board, entity_drawer::death_alpha(t));
            }
            None if self.show_names => self.update_name_label(&mut label, board, 1.0),
            _ if label.is_visible() => label.set_visible(false),
            _ => {}
        }
    }

    /// 独立检查显式给名字，文本变化后立即重排。
    #[func]
    fn set_entity_name(&mut self, id: i64, name: GString) {
        let Some(entity) = self.entities.get_mut(&id) else {
            return;
        };
        entity.name = name.clone();
        if let Some(mut label) = self.get_entity_name_label(id) {
            label.set_text(&name);
        }
        self.relayout();
    }

    /// 独立检查的队色设置。实机由 0x4baa8c 对应的 push_color 传入。
    #[func]
    fn set_entity_name_color(&mut self, id: i64, color: Color) {
        let Some(entity) = self.entities.get_mut(&id) else {
            return;
        };
        entity.ring_color = Some(entity_drawer::Color::new(color.r, color.g, color.b, 1.0));
        if let Some(mut label) = self.get_entity_name_label(id) {
            label.add_theme_color_override(&StringName::from("default_color"), color);
        }
    }

    /// 设置"死了多少刻"（`None` 等价 = 还活着），返回这一帧的名字标签不透明度。
    ///
    /// 算术是 `entity_drawer::death_alpha`（`1 + ticks/(−60)`，封底 0；`ticks >= 60` ⇒ 0）。
    /// 负的 `ticks` 表示"复活"。
    #[func]
    fn set_entity_dead_ticks(&mut self, id: i64, ticks: i64) -> f64 {
        let dead_ticks = if ticks < 0 { None } else { Some(ticks as u32) };
        {
            let Some(entity) = self.entities.get_mut(&id) else {
                return 1.0;
            };
            entity.dead_ticks = dead_ticks;
        }
        self.relayout();
        match dead_ticks {
            None => 1.0,
            Some(t) => entity_drawer::death_alpha(t),
        }
    }

    /// `_ready` 被引擎调用过几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.ready_calls
    }

    /// 独立检查入口。位置表有实体时按 id 顺序走表，未绑定时用 prep。
    /// 实机通过 live_rings 读当前客户端的管理器并按位置表散列序迭代。
    fn rings_for_frame(&mut self) -> Vec<(i64, PrepRing)> {
        if self.pos_table_enabled {
            let table = self.pos_manager.borrow().positions_sorted();
            if !table.is_empty() {
                // 门的数据源：开关关掉 / 没 attach ⇒ `None`（= 上一轮那条 `prep` 近似）。
                let gating =
                    if self.gate_query_enabled { self.gate_managers.clone() } else { None };
                self.gate_source = if gating.is_some() { "managers" } else { "prep" };
                // 真查询那一支的 `V` = `get_fractional_tick`（原版 0x4b2e10）。
                let clock = if gating.is_some() { self.kernel_clock() } else { 0.0 };
                let mut out = Vec::with_capacity(table.len());
                for (id, pos) in table {
                    let id = i64::from(id);
                    let (visible, v) = match &gating {
                        Some(gate) => {
                            self.gate_queried += 1;
                            (gate.passes(id), clock)
                        }
                        // 近似：`prep` 成员（上一轮的门），`v` 也取 `prep` 的。
                        None => {
                            let Some(known) = self.prep.get(&id) else { continue };
                            (true, known.v)
                        }
                    };
                    if !visible {
                        continue;
                    }
                    out.push((
                        id,
                        PrepRing {
                            // x/y/radius **来自位置表**（原版三条 movsd）。
                            board: BoardVec2::new(pos[0], pos[1]),
                            pos_radius: pos[2],
                            v,
                            // `map[i]` 仍只由 `prep` 给（独立节点输入）。
                            base: self.prep.get(&id).and_then(|p| p.base),
                        },
                    ));
                }
                return out;
            }
        }
        // 代偿路径（`prep` 自己那套坐标）：`prep` 是 `BTreeMap` ⇒ 天然 id 升序。
        //
        // **任务 124**：门 2 从此处也生效 —— 原版 `draw` 的两道门
        // （`0x4b32e2 test r14b,r14b` 门 1 / `0x4b34c3 test bl,bl` 门 2）判的是
        // **实体 id**，与"x/y/radius/V 从哪张表取"无关；原版只有一张表，我方有两条路径，
        // 判据必须两条都挂上，否则"换成原版判据"只换了一半（`docs/06-verification.md` (6-169)）。
        //
        // * 没 attach / 开关关掉 ⇒ `gate_source = "prep"`，**与改前逐字相同**（回退口保留）；
        // * attach 且开关打开 ⇒ 按 `get_alive`(`0x454950`) ∧ `is_on_turn`(`0x462b50`) 过滤，
        //   数据源记作 `"managers/prep"`（区别于位置表那一支的 `"managers"`：
        //   两者的坐标/V 来源不同，验收脚本要能分开断言）。
        let gating = if self.gate_query_enabled { self.gate_managers.clone() } else { None };
        let Some(gate) = gating else {
            self.gate_source = "prep";
            return self.prep.iter().map(|(id, prep)| (*id, *prep)).collect();
        };
        self.gate_source = "managers/prep";
        let mut out = Vec::with_capacity(self.prep.len());
        for (id, prep) in &self.prep {
            self.gate_queried += 1;
            if gate.passes(*id) {
                out.push((*id, *prep));
            }
        }
        out
    }

    /// 这一帧的时钟 `V`：原版 `draw` 里 `0x4b2e10 call 0x519530`
    /// （`GraphwarTickHandler::get_fractional_tick`）的读数，本层经 KernelBus 取。
    ///
    /// 没有通道时返回 `0.0`（与 `KernelBus::fractional_tick` 的 `None` 分支同值）。
    fn kernel_clock(&self) -> f64 {
        match crate::_scaffold::root_wiring::kernel_bus() {
            Some(bus) => bus.borrow().fractional_tick(),
            None => 0.0,
        }
    }

    // -----------------------------------------------------------------------
    // 位置表（`GraphwarPlanePosManager`，任务 41）
    // -----------------------------------------------------------------------
    //
    // 原版没有这一组 `#[func]`：表由 `pos_info_event` 的生产者写（`GraphwarRemoteEventHandler`
    // → `set_position`），绘制侧（`draw`/`process`）只读。本类自己持有那张表（见字段文档），
    // 所以**读写两端都在这里**：下面的 `pos_set_position` / `pos_remove` 等价于生产者，
    // 其余是只读观测口（验收脚本用它断言"读的是这张表、顺序是排过序的"）。

    /// 往位置表写一格：`set_position(id, (x, y, radius))`（原版 x86 `0x3c64c0`）。
    ///
    /// 三份 f64 的语义与线格式 `PosInfo` 的 `pos_x` / `pos_y` / `radius` 对齐
    /// （`PlanePos` 的精确写法仍是**推断**，见 `graphwar_plane_pos_manager` 文件头 §四）。
    /// 副作用与原版一致：**同时发一条 `PosInfo`(tag 26)** 到本表的事件队列
    /// （[`Self::pos_event_count`] 数得到）。
    ///
    /// 返回 `false` = `id` 超出 `u32`（原版的键就是 `u32`）。
    #[func]
    fn pos_set_position(&mut self, id: i64, x: f64, y: f64, radius: f64) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        let pos: PlanePos = [x, y, radius];
        self.pos_manager.borrow().set_position(id, pos);
        self.base_mut().queue_redraw();
        true
    }

    /// 从位置表删一格：`handle_entity_removed_event`（原版 x86 `0x3c6b40`，只认 tag 14）。
    ///
    /// 返回"原来有没有"（原版这条路径**不发事件**）。
    #[func]
    fn pos_remove(&mut self, id: i64) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        let removed = self.pos_manager.borrow().get_position(id).is_some();
        self.pos_manager.borrow_mut().handle_entity_removed_event(
            &crate::graphwar_event_queue::QueuedEvent::EntityRemoved { entity_id: id },
        );
        if removed {
            self.base_mut().queue_redraw();
        }
        removed
    }

    /// 位置表里有几个实体（= `get_all_positions().len()`）。
    #[func]
    fn pos_count(&self) -> i64 {
        self.pos_manager.borrow().get_all_positions().len() as i64
    }

    /// `get_all_positions()` 的**原序**（散列序，`未知`）—— 只用于**观测**"原版那个顺序"，
    /// 绘制顺序**不许**依赖它。
    #[func]
    fn pos_ids_raw(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        for id in self.pos_manager.borrow().get_all_positions() {
            out.push(id as i64);
        }
        out
    }

    /// [`GraphwarPlanePosManager::get_all_positions_sorted`]：id 升序，用于诊断。实机 _draw 读取原表顺序。
    #[func]
    fn pos_ids_sorted(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        for id in self.pos_manager.borrow().get_all_positions_sorted() {
            out.push(id as i64);
        }
        out
    }

    /// 表里某个 id 的三份 f64：`[pos_x, pos_y, radius]`；没有这一格 ⇒ 空数组。
    #[func]
    fn pos_get_position(&self, id: i64) -> PackedFloat64Array {
        let mut out = PackedFloat64Array::new();
        let Ok(id) = u32::try_from(id) else {
            return out;
        };
        if let Some(pos) = self.pos_manager.borrow().get_position(id) {
            for v in pos {
                out.push(v);
            }
        }
        out
    }

    /// 最近一次 `_draw` **实际画的实体 id 顺序**（观测点：排序有没有生效）。
    #[func]
    fn pos_drawn_ids(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        for id in &self.last_drawn_ids {
            out.push(*id);
        }
        out
    }

    /// 位置表那条事件队列里积了几条（`set_position` 每条 +1，tag 26 `PosInfo`）。
    #[func]
    fn pos_event_count(&self) -> i64 {
        self.pos_manager.borrow().event_queue.borrow().len() as i64
    }

    // -----------------------------------------------------------------------
    // 门控（任务 46）：`get_alive`(0x454950) + `is_on_turn`(0x462b50) 的真查询
    // -----------------------------------------------------------------------
    //
    // 原版 `EntityDrawer::draw` 的循环体（x86 `0x4b3130`–`0x4b34c3`）：
    //
    // ```text
    // 0x4b3199  call 0x454950      ; get_alive(id)  → 状态字节（1 活 / 0 死 / 2 查不到）
    // 0x4b319e  mov  r14d, eax
    // 0x4b31ac  call 0x462b50      ; is_on_turn(id) → bool
    // 0x4b31b1  mov  ebx, eax
    // 0x4b32e2  test r14b, r14b    ; 门 1：== 0（死）⇒ 跳过（**2 "查不到" 也算过**）
    // 0x4b34c3  test bl, bl        ; 门 2：false ⇒ 跳过
    // ```
    //
    // 两个 manager 原版从 `[root+0x1668] → backend+0x238 → get_module` 取
    // （Life `0x46c2c0` / Turn `0x46b740`）；本层经 `KernelBus` 的容器取回**同一类型**的那一份
    // （[`Self::gate_attach`]）。**拿不到**（没装通道 / 容器里没有）⇒ `gate_managers = None`
    // ⇒ `_draw` 的门回落 `prep` 成员近似 —— 上一轮的行为一条没删。
    //
    // 下面 3 个（`gate_set_alive` / `gate_set_turn` / `gate_advance_turn`）是**验收用的生产者入口**：
    // 原版这些写操作
    // 分别在 `graphwar_remote_event_handler`（生命 / 回合状态同步）与 `game_state_manager` 里，
    // 本层还没有那些模块，所以让验收脚本直接调 manager 的真方法（不是新造一套状态）。

    /// 从 `KernelBus` 的容器里**按类型取回** `LifeManager` + `TurnManager`（= 原版 `draw` 里
    /// 那两次 `get_module`，x86 `0x46c2c0` / `0x46b740`），缓存到本类。
    ///
    /// 返回 `false` = **拿不到**（通道没装，或容器里缺其中一份）⇒ 门回落 `prep`。
    /// 原版每帧在 `draw` 里现取；本层缓存一次（`Rc` 共享，取回的是同一份 manager）。
    #[func]
    fn gate_attach(&mut self) -> bool {
        let Some(bus) = crate::_scaffold::root_wiring::kernel_bus() else {
            return false;
        };
        let (life, turn) = {
            let bus = bus.borrow();
            (bus.wiring().life_manager(), bus.wiring().turn_manager())
        };
        match (life, turn) {
            (Some(life), Some(turn)) => {
                self.gate_managers = Some(GateManagers { life, turn });
                true
            }
            _ => false,
        }
    }

    /// 丢掉缓存的 manager（模拟"拿不到 manager"），返回原来有没有。
    ///
    /// 之后 `_draw` 的门回落 `prep`（验收脚本用它断言回落分支）。
    #[func]
    fn gate_detach(&mut self) -> bool {
        self.gate_managers.take().is_some()
    }

    /// 有没有 attach 到两份 manager。
    #[func]
    fn gate_available(&self) -> bool {
        self.gate_managers.is_some()
    }

    /// 开关当前值（= 导出属性 `gate_query_enabled`）。
    #[func]
    fn gate_enabled(&self) -> bool {
        self.gate_query_enabled
    }

    /// 改开关，返回改完的值。`false` ⇒ 即使 attach 过也一律走 `prep` 近似。
    #[func]
    fn gate_set_enabled(&mut self, on: bool) -> bool {
        self.gate_query_enabled = on;
        self.base_mut().queue_redraw();
        on
    }

    /// 最近一次 `_draw` 的门数据源：`"managers"`（真查询）/ `"prep"`（回落/近似）。
    #[func]
    fn gate_source(&self) -> GString {
        GString::from(self.gate_source)
    }

    /// 累计"用真查询判过的 id"次数（观测点：>0 才证明门真的走了 manager）。
    #[func]
    fn gate_queried(&self) -> i64 {
        self.gate_queried
    }

    /// `LifeManager::get_alive`（x86 `0x454950`）的**原始状态字节**：`1` 活 / `0` 死 /
    /// `2` 查不到（`MISSING_STATE`）。拿不到 manager ⇒ `-1`。
    #[func]
    fn gate_alive(&self, id: i64) -> i64 {
        let Some(gate) = &self.gate_managers else {
            return -1;
        };
        let Ok(id) = u32::try_from(id) else {
            return -1;
        };
        i64::from(gate.life.borrow().get_alive(id))
    }

    /// `TurnManager::is_on_turn`（x86 `0x462b50`）= `id ∈ 当前士兵 ∪ 本回合玩家`。
    #[func]
    fn gate_on_turn(&self, id: i64) -> bool {
        match &self.gate_managers {
            Some(gate) => gate.turn.borrow().is_on_turn(id),
            None => false,
        }
    }

    /// `GraphwarTurnData::get_current_turn_players`（x86 `0x4627c0`）。
    ///
    /// 按 `TurnData[+0x58]` 分两支（任务 50）：同时回合 = 玩家表全部键；顺序回合 = 当前玩家一个
    /// （出场序表 `[+0x8]/[+0x10]` 的第 `[+0x18]` 个）。顺序支缺状态时见
    /// [`TurnManager::sequential_fallback`]（默认回落 = 旧行为）。
    #[func]
    fn gate_current_players(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        if let Some(gate) = &self.gate_managers {
            for id in gate.turn.borrow().get_current_turn_players() {
                out.push(id);
            }
        }
        out
    }

    /// `GraphwarTurnData::get_current_turn_soldiers`（x86 `0x4628d0`）。
    ///
    /// 同时回合 = 每玩家 `soldiers[cursor]`；顺序回合 = **当前玩家**的 `soldiers[cursor]`
    /// （`0x4629de`–`0x462ab4`；该玩家不在玩家表里 ⇒ 空集，不换人）。
    #[func]
    fn gate_current_soldiers(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        if let Some(gate) = &self.gate_managers {
            for id in gate.turn.borrow().get_current_turn_soldiers() {
                out.push(id);
            }
        }
        out
    }

    /// `GraphwarTurnManager::get_turn_mode`（x86 `0x462c10`）：`TurnData[+0x58]` 那个字节。
    ///
    /// `0` = 顺序回合、`1` = 同时回合（判别值与名字见 `graphwar_turn_manager` 模块文档 §7.1）。
    /// 拿不到 manager ⇒ `-1`。
    #[func]
    fn gate_turn_mode(&self) -> i64 {
        match &self.gate_managers {
            Some(gate) => i64::from(gate.turn.borrow().get_turn_mode().byte()),
            None => -1,
        }
    }

    /// **验收用的生产者**：真调 `GraphwarTurnManager::set_turn_mode`（x86 `0x462d20`）。
    ///
    /// 只收 `0` / `1`（严格版；二进制本身不校验，非 0 一律当同时回合）。原版这条写操作在
    /// 远端事件处理器（`TurnModeInfo`，`0x3e41ae`）、游戏服（`0x4500c0`）与 `game_state_manager`
    /// 的两态翻转（`0x476730`）里；本层还没有那些模块。
    #[func]
    fn gate_set_turn_mode(&mut self, mode: i64) -> bool {
        let Some(gate) = self.gate_managers.clone() else {
            return false;
        };
        let Ok(byte) = u8::try_from(mode) else {
            return false;
        };
        let Some(mode) = TurnMode::from_known_byte(byte) else {
            return false;
        };
        gate.turn.borrow_mut().set_turn_mode(mode);
        self.base_mut().queue_redraw();
        true
    }

    /// **验收用的生产者**：真调 `GraphwarTurnData::set_turn`（x86 `0x4638f0`）——
    /// 公告"这个玩家现在用这个士兵"，同时把**当前玩家游标**移到它身上。
    ///
    /// `soldier_id == 0` ⇒ 删掉该玩家的整条记录（`0x463a8b`），出场序表不动。
    #[func]
    fn gate_announce_turn(&mut self, player_id: i64, soldier_id: i64) -> bool {
        let Some(gate) = self.gate_managers.clone() else {
            return false;
        };
        gate.turn.borrow_mut().set_turn(player_id, soldier_id);
        self.base_mut().queue_redraw();
        true
    }

    /// 玩家**出场序表**（`TurnData[+0x8]/[+0x10]`，只由 `set_turn` 追加）。
    #[func]
    fn gate_turn_order(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        if let Some(gate) = &self.gate_managers {
            for id in gate.turn.borrow().turn_order() {
                out.push(*id);
            }
        }
        out
    }

    /// 当前玩家游标指向谁（`TurnData[+0x18]` 那一格）；`-1` = 没有（序表空 / 拿不到 manager）。
    #[func]
    fn gate_current_player(&self) -> i64 {
        match &self.gate_managers {
            Some(gate) => gate.turn.borrow().current_player().unwrap_or(-1),
            None => -1,
        }
    }

    /// 顺序支需要的状态齐不齐（模式 = 顺序 **且** 游标指得到一个玩家）。
    /// `false` + 顺序模式 ⇒ 走回落开关那条路。
    #[func]
    fn gate_sequential_state(&self) -> bool {
        match &self.gate_managers {
            Some(gate) => gate.turn.borrow().sequential_state_available(),
            None => false,
        }
    }

    /// 回落开关当前值（`TurnManager::sequential_fallback`，默认 `true`）。
    #[func]
    fn gate_sequential_fallback(&self) -> bool {
        match &self.gate_managers {
            Some(gate) => gate.turn.borrow().sequential_fallback(),
            None => false,
        }
    }

    /// 改回落开关，返回改完的值。`false` ⇒ 顺序支缺状态时按二进制返回**空集**。
    #[func]
    fn gate_set_sequential_fallback(&mut self, on: bool) -> bool {
        let Some(gate) = self.gate_managers.clone() else {
            return false;
        };
        let on = gate.turn.borrow_mut().set_sequential_fallback(on);
        self.base_mut().queue_redraw();
        on
    }

    /// **验收用的生产者**：真调 `GraphwarLifeManager::set_alive`（x86 `0x454b40`）。
    ///
    /// 原版这条写操作在远端事件处理器里（`life_info_event` 那条链）；本层还没有那个模块。
    /// 拿不到 manager ⇒ `false`。
    #[func]
    fn gate_set_alive(&mut self, id: i64, alive: bool) -> bool {
        let Some(gate) = self.gate_managers.clone() else {
            return false;
        };
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        gate.life.borrow_mut().set_alive(id, alive, None);
        self.base_mut().queue_redraw();
        true
    }

    /// **验收用的生产者**：在那个 `TurnManager` 上登记一个玩家（`player_id` + 轮转士兵表）。
    ///
    /// 游标从 0 起（[`crate::graphwar_turn_manager::PlayerTurns::new`] 的口径）。
    #[func]
    fn gate_set_turn(&mut self, player_id: i64, soldiers: PackedInt64Array) -> bool {
        let Some(gate) = self.gate_managers.clone() else {
            return false;
        };
        let ids: Vec<i64> = (0..soldiers.len()).map(|i| soldiers[i]).collect();
        gate.turn.borrow_mut().add_player(player_id, Team::One, ids);
        self.base_mut().queue_redraw();
        true
    }

    /// **验收用的生产者**：推进该玩家的游标到**下一个活着的士兵**（= `next_turn` `0x463da0`
    /// 的轮转那一半，存活谓词就是 `life_manager` 状态字节 `& 1`，`0x463fbb`）。
    ///
    /// 返回新的"当前士兵"，`-1` = 拿不到 manager / 没有该玩家。
    #[func]
    fn gate_advance_turn(&mut self, player_id: i64) -> i64 {
        let Some(gate) = self.gate_managers.clone() else {
            return -1;
        };
        let life = Rc::clone(&gate.life);
        // `TurnManager::next_shooter` 收的是**状态字节**（`& 1` 判活由它内部做，
        // 与 `0x463fbb` 的 `test $0x1` 同一个谓词）；越界 id 按"查不到"（2）处理。
        let next = gate.turn.borrow_mut().next_shooter(player_id, |soldier_id| {
            match u32::try_from(soldier_id) {
                Ok(id) => life.borrow().get_alive(id),
                Err(_) => MISSING_STATE,
            }
        });
        self.base_mut().queue_redraw();
        next.unwrap_or(-1)
    }

    // -----------------------------------------------------------------------
    // 准备圈（`_draw` 的输入与观测口）
    // -----------------------------------------------------------------------

    /// 独立检查显式指定棋盘坐标、半径和小数 tick，保留手动设置的闭合起点。
    #[func]
    fn set_ring(&mut self, id: i64, x: f64, y: f64, pos_radius: f64, v: f64) {
        // 更新时**保留**已有的 base：原版 `map[i]` 是"该士兵的起始量"，不随每帧调用而变。
        let base = self.prep.get(&id).and_then(|p| p.base);
        self.prep.insert(
            id,
            PrepRing {
                board: BoardVec2::new(x, y),
                pos_radius,
                v,
                base,
            },
        );
        self.base_mut().queue_redraw();
    }

    /// 对应 `0x4b34e0`–`0x4b34e6` 的**查表命中**：哈希表里有这具士兵的起始量
    /// ⇒ `H = min(π/6 + (V − base)/60, 1.0733774899765125)`。
    ///
    /// 没标成准备态（没调过 [`Self::set_ring`]）时返回 `false` 且什么也不做。
    #[func]
    fn set_ring_base(&mut self, id: i64, base: f64) -> bool {
        let ok = match self.prep.get_mut(&id) {
            Some(prep) => {
                prep.base = Some(base);
                true
            }
            None => false,
        };
        if ok {
            self.base_mut().queue_redraw();
        }
        ok
    }

    /// 对应 `0x4b34e6 je 0x4b35b4`：**查不到** ⇒ `H` 恒为 `π/6`（60° 单段）。
    #[func]
    fn clear_ring_base(&mut self, id: i64) -> bool {
        let ok = match self.prep.get_mut(&id) {
            Some(prep) => {
                prep.base = None;
                true
            }
            None => false,
        };
        if ok {
            self.base_mut().queue_redraw();
        }
        ok
    }

    /// 删除独立节点的准备圈输入，返回删除前是否存在。
    #[func]
    fn clear_ring(&mut self, id: i64) -> bool {
        let removed = self.prep.remove(&id).is_some();
        if removed {
            self.base_mut().queue_redraw();
        }
        removed
    }

    /// 现在有几具士兵处于准备态（`_draw` 只画这些）。
    #[func]
    fn ring_count(&self) -> i64 {
        if let Some(backend) = &self.backend {
            let Some(backend) = backend.upgrade() else { return 0 };
            let backend = backend.borrow();
            let Some(client) = &backend.client else { return 0 };
            let modules = client.modules.borrow();
            let pos = modules.get_module::<GraphwarPlanePosManager>().unwrap();
            let turns = modules.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>().unwrap();
            let life = modules.get_module::<LifeState>().unwrap();
            let ids = pos.borrow().get_all_positions();
            return ids.into_iter().filter(|&id| {
                is_drawable_alive_byte(life.borrow().get_alive(id)) && turns.borrow().is_on_turn(id)
            }).count() as i64;
        }
        self.prep.len() as i64
    }

    /// `_draw` 被引擎调用过几次（观测点）。
    #[func]
    fn draw_call_count(&self) -> i64 {
        self.draw_calls
    }

    /// 累计发出过几条 `draw_arc`（观测点）。
    #[func]
    fn drawn_arc_total(&self) -> i64 {
        self.arc_total
    }

    /// 累计发出过几个 `draw_polygon`（箭头，观测点）。
    #[func]
    fn drawn_polygon_total(&self) -> i64 {
        self.polygon_total
    }

    /// 最近一次 `_draw` 发了几条弧（一具准备态士兵恒 `3`）。
    #[func]
    fn last_arc_count(&self) -> i64 {
        self.last_arcs.len() as i64
    }

    /// 最近一次 `_draw` 用的 `draw_set_transform` 实参 `[pos.x, pos.y, scale.x, scale.y]`
    /// （`rotation` 恒 0 ⇒ 不返回；还没画过 ⇒ 四个 0）。
    ///
    /// 期望值 = [`ring_transform`]：`pos = size × 0.5`、`scale = (mirror ? -k : k, -k)`、
    /// `k = size.x / 50`。
    #[func]
    fn last_transform(&self) -> PackedFloat64Array {
        let mut out = PackedFloat64Array::new();
        for v in self.last_transform {
            out.push(v);
        }
        out
    }

    /// 最近一次 `_draw` 的第 `index` 条弧的**全部实参**，按 `draw_arc` 的形参序：
    ///
    /// ```text
    /// [cx, cy, radius, start_angle, end_angle, point_count, width, antialiased, r, g, b, a]
    /// ```
    ///
    /// 都是 **f32 加宽成 f64**的值 = 引擎真正收到的数。⚠️ 单位是**棋盘单位**（不是画布像素）：
    /// 原版把投影交给 `draw_set_transform`（见 [`ring_transform`]），所以 `cx/cy` 就是
    /// `PosInfo` 的 x/y 原值、`radius = pos_radius × 1.5`、`width = 0.3`。越界返回空数组。
    #[func]
    fn last_arc(&self, index: i64) -> PackedFloat64Array {
        let mut out = PackedFloat64Array::new();
        let Ok(index) = usize::try_from(index) else {
            return out;
        };
        let Some(a) = self.last_arcs.get(index) else {
            return out;
        };
        for v in [
            a.center.0 as f64,
            a.center.1 as f64,
            a.radius as f64,
            a.start_angle as f64,
            a.end_angle as f64,
            a.point_count as f64,
            a.width as f64,
            if a.antialiased { 1.0 } else { 0.0 },
            a.color.0 as f64,
            a.color.1 as f64,
            a.color.2 as f64,
            a.color.3 as f64,
        ] {
            out.push(v);
        }
        out
    }

    /// 最近一次 `_draw` 的第 `index` 个箭头多边形的顶点（**画布像素**）。
    ///
    /// 3 个顶点，按原版 push 顺序：尖端（半径 `r` 上）、底边（半径 `r+0.5`、`θ−6°`）、
    /// 底边（`θ+6°`）。越界返回空数组。
    #[func]
    fn last_polygon(&self, index: i64) -> PackedVector2Array {
        let mut out = PackedVector2Array::new();
        let Ok(index) = usize::try_from(index) else {
            return out;
        };
        let Some(points) = self.last_polys.get(index) else {
            return out;
        };
        for p in points {
            out.push(*p);
        }
        out
    }

    /// `_process` 被引擎调用过几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.process_calls
    }

    /// `on_resized` 被引擎调用过几次（`resized` 信号真的连上了吗）。
    #[func]
    fn resized_call_count(&self) -> i64 {
        self.resized_calls
    }

    /// `resized` 信号的接收方法（原版 [`entity_drawer::RESIZED_HANDLER`] 就叫这个名字）。
    ///
    /// 它是 `#[func]` 所以能被 `Callable::from_object_method` 找到，也就意味着**GDScript 也能直接调**。
    #[func]
    fn on_resized(&mut self) {
        self.resized_calls += 1;
        self.kernel_dirty = true;
        if self.backend.is_none() {
            self.relayout();
        }
    }

    // -----------------------------------------------------------------------
    // 贴图（`GraphwarTextureLoader` 三张表的入口，§51）
    // -----------------------------------------------------------------------

    /// 换一个实体的外观（三张贴图的名字），返回 `false` = 没有这个实体。
    ///
    /// **这是我方接线**：原版没有这个 `#[func]`。原版的名字**不在** `EntityDrawer` 的任何字段里——
    /// `get_entity_{skin,face,hat}_sprite` 缓存未命中时才 `get_module::<GraphwarGraphicsManager>`
    /// 再查那三张表（`+0x18/+0x48/+0x78`，键 = 实体 id），见 `docs/16-client.md` §46.3。
    /// 实机每层精灵第一次创建时读取名字。此接口用于独立预览，允许直接换图。
    ///
    /// 名字就是 `GraphwarTextureLoader` 三张表的键：皮肤 23 个、脸 17 个、帽子 28 个
    /// （`src/graphwar_texture_loader.rs` 的 `SKINS` / `FACES` / `HATS`）。靶子用
    /// `("target", "no_face", "no_hat")`——`res://skins/target.svg` 就在皮肤表里。
    #[func]
    fn set_entity_look(&mut self, id: i64, skin: GString, face: GString, hat: GString) -> bool {
        self.apply_look(
            id,
            EntityLook {
                skin: skin.to_string(),
                face: face.to_string(),
                hat: hat.to_string(),
            },
        )
    }

    /// 真正换装的那一半：写 `look` + 三张 `Sprite2D.texture` + 重摆。
    ///
    /// [`Self::set_entity_look`] 与 [`Self::kernel_pump`] 共用这一份预览逻辑。
    fn apply_look(&mut self, id: i64, look: EntityLook) -> bool {
        let Some(entity) = self.entities.get_mut(&id) else {
            return false;
        };
        entity.look = look;
        self.refresh_textures(id);
        self.relayout();
        true
    }

    /// 某个实体当前的三条外观名：`[skin, face, hat]`；没有这个实体 ⇒ 空数组。
    #[func]
    fn entity_look(&self, id: i64) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        if let Some(backend) = self.backend.as_ref().and_then(|weak| weak.upgrade()) {
            use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
            let backend = backend.borrow();
            let Some(client) = backend.client.as_ref() else { return out };
            let Ok(key) = u32::try_from(id) else { return out };
            if client.get_module::<GraphwarPlanePosManager>().borrow().get_position(key).is_none() {
                return out;
            }
            let graphics = client.get_module::<GraphwarGraphicsManager>();
            let graphics = graphics.borrow();
            for table in [&graphics.skins, &graphics.faces, &graphics.hats] {
                out.push(&GString::from(table.get(&key).map_or("", String::as_str)));
            }
            return out;
        }
        let Some(entity) = self.entities.get(&id) else {
            return out;
        };
        out.push(&GString::from(entity.look.skin.as_str()));
        out.push(&GString::from(entity.look.face.as_str()));
        out.push(&GString::from(entity.look.hat.as_str()));
        out
    }

    /// 某个实体第 `layer` 层（0 皮肤 / 1 脸 / 2 帽子）贴图的 `resource_path`。
    ///
    /// 真贴图 ⇒ `res://assets/skins/yellow.ctex` 这种；**纯色兜底 ⇒ 空串**
    /// （`ImageTexture::create_from_image` 造出来的资源没有路径）。验收脚本就靠这一条
    /// 区分"真贴图"与"退化"。
    #[func]
    fn sprite_texture_path(&self, id: i64, layer: i64) -> GString {
        let empty = GString::new();
        let Ok(key) = u32::try_from(id) else {
            return empty;
        };
        let Some(sprite) = usize::try_from(layer)
            .ok()
            .and_then(|i| self.sprites.get(i))
            .and_then(|table| table.get(&key))
        else {
            return empty;
        };
        sprite
            .get_texture()
            .map(|texture| texture.get_path())
            .unwrap_or(empty)
    }

    /// 贴图统计：`[从磁盘加载成功数, 退化纯色数, 缺失名字数]`（观测点）。
    #[func]
    fn texture_stats(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        out.push(self.loaded_textures);
        out.push(self.fallback_textures);
        out.push(self.missing_assets.len() as i64);
        out
    }

    /// 缺哪些资产（`"skins/yellow"` 这种，去重、保序）。空 = 全部命中。
    #[func]
    fn missing_assets(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for missing in &self.missing_assets {
            out.push(&GString::from(missing.as_str()));
        }
        out
    }

    /// 资产目录就绪吗（`<assets_root>/MANIFEST.tsv` 在不在）。
    ///
    /// 判据与 `client/src/ui/assets.gd` 的 `GwAssets::available()` 一致：以清单文件为准，
    /// "解了一半的目录不算就绪"。`assets_root` 为空串 ⇒ `false`。
    #[func]
    fn assets_available(&self) -> bool {
        if self.assets_root.is_empty() {
            return false;
        }
        let manifest = format!("{}/{}", self.assets_root, ASSETS_MANIFEST);
        FileAccess::file_exists(&GString::from(manifest.as_str()))
    }

    // -----------------------------------------------------------------------
    // 四个取子节点的函数（原版 `get_entity_*`，T102 落码）
    // -----------------------------------------------------------------------
    //
    // 原版 `process` 每帧对每个实体调这 4 个（`docs/16` §21.5 的调用序：
    // skin → face → hat → label，三次 `?` 早退）。返回值 = 子节点句柄，
    // **取不到就不画**（原版是 `Option`，`?` 掉整具实体）。
    //
    // 三张精灵表各自按实体 id 懒建。共用取贴图和创建 Sprite2D 的代码。

    /// 原版 `EntityDrawer::get_entity_skin_sprite` —— **x86 `0x4bb6b0` / arm64 `0x4c1068`**（1236 B）。
    ///
    /// 体（**观测**；本轮逐条读 `0x4bb6b0`，`addr_probe.py dis 0x4bb6b0`）：
    ///
    /// ```text
    /// cmp qword ptr [rsi+0x60],0        ; ① skin 名字表空？空 ⇒ 直接返回 None（je 返回路径）
    /// call 0x47dec0                     ; ② 用 u32 实体 id 走 hashbrown 的 hash
    /// call 0x46a8e0                     ; ③ get_module::<GraphwarGraphicsManager>（docs/16 §46.3）
    /// call 0x47dec0 / 0x47daa0          ; ④ 再两次 hash（名字表 / loader 表各一把）
    /// call 0x3ed540                     ; ⑤ Sprite2D 的 default_instance（引用串 'Sprite2D'）
    /// call *[0x9bc0b8]                  ; ⑥ CanvasItem::set_texture_filter(4)
    /// call *[0x9bc0c0]                  ; ⑦ Sprite2D::set_flip_v(true)
    /// call *[0x9bb260]                  ; ⑧ Node::add_child
    /// ```
    ///
    /// 返回 `Option<Gd<Sprite2D>>`（表未命中 ⇒ `None`；名字表未命中同样 `None`）。
    fn get_entity_skin_sprite(
        &mut self,
        id: i64,
        live: Option<(&GraphwarGameClient, &GodotTextureLoader)>,
    ) -> Option<Gd<Sprite2D>> {
        self.entity_sprite(id, EntityChildNode::SkinSprite, live)
    }

    /// 原版 `EntityDrawer::get_entity_face_sprite` —— **x86 `0x4bb0a0` / arm64 `0x4c0b94`**（1236 B）。
    ///
    /// 与 skin 那个**逐指令同形**，只有一处结构性差异（**逐位**）：
    /// `cmp qword ptr [rsi+0x90],0` / `lea rdi,[r15+0x98]`（= 脸的**名字**表 `+0x78` + `RcBox` 的 `+0x18`）。
    /// 两条 FDE 尺寸也**逐字节相同**（都是 `0x60d`，`addr_probe.py fde 0x4bb0a0` / `0x4bb6b0`）
    /// ——这是"两个函数是同一段源码的两份实例"的独立旁证。
    fn get_entity_face_sprite(
        &mut self,
        id: i64,
        live: Option<(&GraphwarGameClient, &GodotTextureLoader)>,
    ) -> Option<Gd<Sprite2D>> {
        self.entity_sprite(id, EntityChildNode::FaceSprite, live)
    }

    /// 原版 `EntityDrawer::get_entity_hat_sprite` —— **x86 `0x4b9e70` / arm64 `0x4bfbb0`**（1236 B）。
    ///
    /// 表偏移 `cmp qword ptr [rsi+0xc0],0` / `lea rdi,[r15+0xc8]`（帽子名字表 `+0xa8` + `0x18`）。
    /// ⚠️ 它的 x86 FDE 比 face/skin 多 **0x1f B**（`0x62c` vs `0x60d`，`addr_probe.py fde`）：
    /// arm64 三份 `st_size` 是**完全相同**的 1236 ⇒ 多出来的是 x86 侧一处展开差异（**未解**，
    /// 缺的证据：逐指令 diff 到具体那 31 字节）。**这一条不影响返回值语义**（表/节点/调用序三者一致）。
    fn get_entity_hat_sprite(
        &mut self,
        id: i64,
        live: Option<(&GraphwarGameClient, &GodotTextureLoader)>,
    ) -> Option<Gd<Sprite2D>> {
        self.entity_sprite(id, EntityChildNode::HatSprite, live)
    }

    /// 原版 `EntityDrawer::get_entity_name_label` —— **x86 `0x4ba4a0` / arm64 `0x4c0084`**（2832 B）。
    ///
    /// 0x4ba581 检查脏标志。只有标签在脏帧要释放旧节点后重建。
    /// 0x4baa29 的场景路径为 res://name_label.tscn，文本由原版 append_text 写入。
    fn get_entity_name_label(&mut self, id: i64) -> Option<Gd<RichTextLabel>> {
        let key = u32::try_from(id).ok()?;
        if let Some(label) = self.name_labels.get(&key) {
            if self.backend.is_none() || !self.kernel_dirty {
                return Some(label.clone());
            }
            self.name_labels.remove(&key)?.queue_free();
        }

        let content = if let Some(backend) = &self.backend {
            use crate::graphwar_color_manager::GraphwarColorManager;
            use crate::graphwar_name_manager::GraphwarNameManager;
            let backend = backend.upgrade()?;
            let backend = backend.borrow();
            let modules = backend.client.as_ref()?.modules.borrow();
            let soldiers = modules.get_module::<crate::graphwar_soldier_manager::SoldierTable>()?;
            let names = modules.get_module::<GraphwarNameManager>()?;
            let colors = modules.get_module::<GraphwarColorManager>()?;
            let data = entity_drawer::NameLabelContent::for_soldier(
                key,
                self.base().get_size().x,
                &soldiers.borrow(),
                &names.borrow(),
                &colors.borrow(),
            )?;
            Some(data)
        } else {
            None
        };
        let mut label =
            load::<PackedScene>(entity_drawer::NAME_LABEL_SCENE).instantiate_as::<RichTextLabel>();
        if let Some(content) = content {
            label.push_color(color_of(content.color));
            label.push_font_size(content.font_size);
            label.push_outline_size(content.outline_size);
            label.push_outline_color(color_of(content.outline_color));
            label.append_text(&GString::from(content.text.as_str()));
            // 0x4bac57、0x4bac74、0x4bac91。实测恰好三个 pop。
            label.pop();
            label.pop();
            label.pop();
        } else {
            // 独立节点接口的脚本可以在没有客户端模块时显式指定名字。
            label.set_text(&self.entities.get(&id)?.name);
        }
        self.base_mut().add_child(&label);
        self.name_labels.insert(key, label.clone());
        Some(label)
    }

    fn entity_sprite(
        &mut self,
        id: i64,
        kind: EntityChildNode,
        live: Option<(&GraphwarGameClient, &GodotTextureLoader)>,
    ) -> Option<Gd<Sprite2D>> {
        let key = u32::try_from(id).ok()?;
        let index = kind.sprite_index()?;
        if let Some(sprite) = self.sprites[index].get(&key) {
            return Some(sprite.clone());
        }
        let texture = if let Some((client, loader)) = live {
            // 0x4bb7a7..0x4bba59。两次查询都须命中，使用实体本身的 id。
            let graphics = client.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
            let graphics = graphics.borrow();
            match kind {
                EntityChildNode::SkinSprite => loader.get_skin_texture(graphics.skins.get(&key)?),
                EntityChildNode::FaceSprite => loader.get_face_texture(graphics.faces.get(&key)?),
                EntityChildNode::HatSprite => loader.get_hat_texture(graphics.hats.get(&key)?),
                EntityChildNode::NameLabel => None,
            }?
        } else {
            let name = self.entities.get(&id)?.look.name_for(kind)?.to_owned();
            self.texture_for(kind, &name)?
        };
        let mut sprite = Sprite2D::new_alloc();
        sprite.set_texture(&texture);
        sprite.set_texture_filter(TextureFilter::LINEAR_WITH_MIPMAPS);
        sprite.set_flip_v(entity_drawer::SPRITE_FLIP_V);
        self.base_mut().add_child(&sprite);
        self.sprites[index].insert(key, sprite.clone());
        Some(sprite)
    }

    fn refresh_textures(&mut self, id: i64) {
        let Ok(key) = u32::try_from(id) else { return };
        for kind in entity_drawer::ENTITY_CHILD_NODES {
            let Some(i) = kind.sprite_index() else {
                continue;
            };
            let Some(mut sprite) = self.sprites[i].get(&key).cloned() else {
                continue;
            };
            let Some(name) = self.entities[&id].look.name_for(kind) else {
                continue;
            };
            if let Some(texture) = self.texture_for(kind, &name.to_owned()) {
                sprite.set_texture(&texture);
            }
        }
    }

    /// 取某一层、某个名字的贴图（懒加载 + 缓存 + 兜底）。
    ///
    /// 三步，顺序就是原版 `get_entity_skin_sprite`（x86 `0x4bb6b0`）那三步：
    ///
    /// ```text
    /// ① 名字 → loader 的表 → res://skins|faces|hats/<名>.svg   （原版：HashMap<String, Gd<Texture2D>>
    ///                                                            的 getter，表 +0x150/+0x180/+0x1b0）
    /// ② 路径 → 磁盘上的真贴图（本切片：res://assets/<dir>/<名>.ctex）→ Sprite2D.set_texture
    /// ③ 拿不到 ⇒ **纯色兜底**（原版没有这一条：`get_*_texture` 未命中直接返回 None，
    ///    调用方 `?` 掉；我们的客户端必须能在没有 assets 的机器上跑）
    /// ```
    ///
    /// 返回 `Gd<Texture2D>` 的**克隆**：`Gd` 是引用计数智能指针（`ImageTexture` 是 `RefCounted`），
    /// 缓存里留一份、给 sprite 挂一份，两份都有效。
    fn texture_for(&mut self, kind: EntityChildNode, name: &str) -> Option<Gd<Texture2D>> {
        let texture_kind = texture_kind(kind)?;
        let cache_key = (texture_kind as u8, name.to_string());
        if let Some(texture) = self.textures.get(&cache_key) {
            return Some(texture.clone());
        }

        // ① 原版 loader 的三张表（纯逻辑那侧）按名字查路径。
        let res_path = match texture_kind {
            TextureKind::Skin => self.loader.get_skin_texture(name).cloned(),
            TextureKind::Face => self.loader.get_face_texture(name).cloned(),
            TextureKind::Hat => self.loader.get_hat_texture(name).cloned(),
        };

        // ② 名字在表里 ⇒ 去资产目录要真贴图。
        let mut texture = None;
        if let Some(res_path) = res_path {
            if let Some((_path, loaded)) = load_asset_texture(&self.assets_root.to_string(), &res_path)
            {
                self.loaded_textures += 1;
                texture = Some(loaded);
            } else {
                // 名字合法、资产不在（或资产根为空）⇒ 缺的就是这一份。
                self.note_missing(&res_path);
            }
        } else {
            // 名字不在原版表里：**不是**资产问题，是我们（或调用方）给了个不存在的名字。
            self.note_missing_unknown(texture_kind, name);
        }

        // ③ 兜底：程序生成的纯色（边长 `texture_size`，颜色按层）。
        let texture = texture.unwrap_or_else(|| {
            self.fallback_textures += 1;
            solid_texture(self.texture_size as i32, layer_color(kind.texture_method().unwrap_or("")))
                .unwrap_or_else(|| {
                    godot_error!("EntityDrawer: 连纯色 ImageTexture 都建不出来（texture_size = {}）", self.texture_size);
                    ImageTexture::new_gd().upcast::<Texture2D>()
                })
        });

        self.textures.insert(cache_key, texture.clone());
        Some(texture)
    }

    /// 记一条"缺这份资产"，并在**第一次**遇到时打一条警告（不刷屏）。
    ///
    /// `res_path` 是原版表里的 `res://skins/yellow.svg`；日志里写成 `skins/yellow` 更好读。
    fn note_missing(&mut self, res_path: &str) {
        let rel = res_path
            .strip_prefix("res://")
            .unwrap_or(res_path)
            .strip_suffix(".svg")
            .unwrap_or(res_path.strip_prefix("res://").unwrap_or(res_path));
        if self.missing_assets.iter().any(|m| m == rel) {
            return;
        }
        self.missing_assets.push(rel.to_string());
        if self.assets_root.is_empty() {
            godot_warn!("EntityDrawer: 没有资产目录（assets_root 为空）⇒ {rel} 退化成纯色；把 assets_root 设回 \"{DEFAULT_ASSETS_ROOT}\" 再跑 tools/extract_assets.py 就能拿回真贴图");
        } else {
            godot_warn!(
                "EntityDrawer: 缺少贴图资产 {rel}（{} 下没有 {rel}.ctex/png/webp/svg）⇒ 退化成纯色",
                self.assets_root
            );
        }
    }

    /// 名字不在 `GraphwarTextureLoader` 的表里时记一条（这类"缺"不是资产问题）。
    fn note_missing_unknown(&mut self, kind: TextureKind, name: &str) {
        let dir = match kind {
            TextureKind::Skin => "skins",
            TextureKind::Face => "faces",
            TextureKind::Hat => "hats",
        };
        let rel = format!("{dir}/{name}");
        if self.missing_assets.iter().any(|m| m == &rel) {
            return;
        }
        self.missing_assets.push(rel.clone());
        godot_warn!("EntityDrawer: 名字 {name:?} 不在 GraphwarTextureLoader 的 {dir} 表里（退化成纯色）");
    }

    // -----------------------------------------------------------------------
    // 内核事件通道（任务 42，`docs/16-client.md` §46）—— **本文件唯一的一处新增接线**
    // -----------------------------------------------------------------------
    //
    // 原版这条链（逐环节地址见 §46）：
    //
    // ```text
    // ready  (x86 0x4b4130 / arm64 0x4bab44)
    //   └─ 6 × GraphwarBackend::subscribe_to_event   x86 0x514b40 / arm64 0x406e80
    //        pos_info_event / life_info_event / entity_removed_event /
    //        skin|face|hat_graphics_info_event     (entity_drawer::READY_EVENTS)
    //        ⇒ 六份独立捕获共用一段闭包代码   x86 0x4b4990 / arm64 0x4bb378
    //          闭包体只有一句： self[+0x108] = 1   （x86 0x4b4a13 `mov byte [rax+0x108],1`）
    // process (x86 0x4b4b60) / draw (x86 0x4b2890)
    //   └─ **拉**：PlanePosManager::get_all_positions/get_position（x86 0x3c66a0 / 0x3c62b0）
    //             get_entity_*_sprite → GraphicsManager 的三张表（x86 0x46a8e0 + 内联查表）
    //   └─ process 末尾 self[+0x108] = 0         （x86 0x4b5409）
    // ```
    //
    // ⇒ **事件不带数据**，它只是"脏"信号；数据是每帧从 manager 的表里拉的。
    // 这就是把"按回合状态代填 prep / 按 id 判靶子代填外观"换成真链路的那一步：
    // `prep` 与 `EntityLook` 现在由**位置表/外观表**填，不再由调用方猜。
    //
    // ⚠️ 我方差异（**scaffold**）：原版拿 manager 的路径是
    // `节点 → GraphwarRootNode +0x1668 → GraphwarBackend +0x220 → 容器 → get_module`；
    // 本层没有那条对象图 ⇒ 走 `_scaffold::root_wiring` 的 thread-local 通道
    // （`install_kernel_bus` / `kernel_bus`），两步 `get_module` 仍是原版语义。

    /// 这个类订阅的那 6 条事件（= [`entity_drawer::READY_EVENTS`] 的判别值）。
    ///
    /// `READY_EVENTS` 是**名字**（`.rodata` 原文），这里把它换成 `0x3d38f0` 解出的判别值；
    /// 单测 `kernel_events_are_the_six_ready_names` 钉住两边同源。
    fn is_kernel_event(tag: u16) -> bool {
        entity_drawer::READY_EVENTS.iter().any(|name| {
            crate::events::Event::from_dispatch_name(name)
                .is_some_and(|event| event.wire_tag() == tag)
        })
    }

    /// 订阅那 6 条事件（= 原版 `ready` 里的 6 次 `GraphwarBackend::subscribe_to_event`）。
    ///
    /// 返回真的订上去几条（原版 = 6）。第一次调用会**装**一条内核事件通道
    /// （[`crate::_scaffold::root_wiring::install_kernel_bus`]，幂等）。
    #[func]
    fn kernel_subscribe(&mut self) -> i64 {
        let bus = crate::_scaffold::root_wiring::install_kernel_bus();
        let mut bus = bus.borrow_mut();
        let mut n = 0;
        for name in entity_drawer::READY_EVENTS {
            if bus.subscribe(name) {
                n += 1;
            }
        }
        self.kernel_subscriptions = n;
        n
    }

    /// 往位置表里写一格：真调 `GraphwarPlanePosManager::set_position`（x86 `0x3c64c0`）。
    ///
    /// **这是给验收脚本用的生产端入口**（原版这条调用在 `graphwar_remote_event_handler`
    /// x86 `0x3e2830` 的 `0x3e3347`，本 crate 还没有那个模块）。返回 `false` = 通道没装。
    #[func]
    fn kernel_push_position(&mut self, id: i64, x: f64, y: f64, radius: f64) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        match crate::_scaffold::root_wiring::kernel_bus() {
            Some(bus) => bus.borrow().set_position(id, [x, y, radius]),
            None => false,
        }
    }

    /// 往外观表里写一格：真调 `GraphwarGraphicsManager::set_{skin,face,hat}_graphics`。
    ///
    /// `layer`：0 皮肤 / 1 脸 / 2 帽子（对应三张表 `+0x18` / `+0x48` / `+0x78`）。
    /// **验收用的生产端入口**（原版调用点在远端事件处理器与 game_state_manager，见 §46.3）。
    #[func]
    fn kernel_push_graphics(&mut self, id: i64, layer: i64, name: GString) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        let kind = match layer {
            0 => crate::graphwar_graphics_manager::GraphicsKind::Skin,
            1 => crate::graphwar_graphics_manager::GraphicsKind::Face,
            2 => crate::graphwar_graphics_manager::GraphicsKind::Hat,
            _ => return false,
        };
        match crate::_scaffold::root_wiring::kernel_bus() {
            Some(bus) => bus.borrow().set_graphics(kind, id, &name.to_string()),
            None => false,
        }
    }

    /// **一帧的通道处理**：先投递（只置脏），脏了就回表里拉（位置 + 外观）。
    ///
    /// 返回这一次投递给本类的订阅事件条数（`-1` = 通道没装）。
    /// 拉的动作与返回值分开记（[`Self::kernel_pulled`] / [`Self::ring_count`]），
    /// 因为原版这两步在**不同函数**里（`process_events` 置脏、`process`/`draw` 拉）。
    #[func]
    fn kernel_pump(&mut self) -> i64 {
        let Some(bus) = crate::_scaffold::root_wiring::kernel_bus() else {
            return -1;
        };

        // ① 投递：原版 `GraphwarEventHandler::process_events`（arm64 `0x486970`）→ 六条闭包
        let delivered = {
            let mut bus = bus.borrow_mut();
            bus.pump()
        };
        let mut mine = 0i64;
        for event in &delivered {
            let tag = event.wire_tag();
            self.kernel_last_tags.push(i64::from(tag));
            if Self::is_kernel_event(tag) {
                mine += 1;
            }
        }
        // 观测口只留最近 64 条（长会话里别无限长）
        if self.kernel_last_tags.len() > 64 {
            let drop = self.kernel_last_tags.len() - 64;
            self.kernel_last_tags.drain(..drop);
        }
        self.kernel_pumps += 1;
        self.kernel_events += mine;
        if mine > 0 {
            // 原版闭包唯一的一句：`self[+0x108] = 1`
            self.kernel_dirty = true;
        }

        // ② 拉位置表（原版 `draw` 0x4b2e32/0x4b314b、`process` 0x4b4f24/0x4b5004）
        //
        // ⚠️ **每次都拉**，不是"脏了才拉"：原版 `draw` 里 `get_all_positions` / `get_position`
        // 是无条件调用的（`0x4b2e32` / `0x4b314b` 在直线代码上，前面没有拿 `+0x108` 做分支）；
        // `+0x108` 那个脏标志在 `process` 里只管"要不要建新实体节点"那一段（`0x4b5044`）。
        let positions = bus.borrow().positions();
        let clock = bus.borrow().fractional_tick();
        let mut live: Vec<i64> = Vec::with_capacity(positions.len());
        for (id, pos) in positions {
            let id = i64::from(id);
            live.push(id);
            // `map[i]`（`base`）照旧由 `set_ring_base` 那条路给，拉的时候**保留**（独立检查）
            let base = self.prep.get(&id).and_then(|p| p.base);
            self.prep.insert(
                id,
                PrepRing {
                    board: BoardVec2::new(pos[0], pos[1]),
                    pos_radius: pos[2],
                    v: clock,
                    base,
                },
            );
        }
        // 表里没有的 ⇒ 不再画。原版 `draw` 遍历的就是这张表的**全部键**（`get_all_positions`）。
        self.prep.retain(|id, _| live.contains(id));
        self.kernel_pulled += live.len() as i64;

        // ③ 拉外观表（原版 `get_entity_{skin,face,hat}_sprite` 里那三次 `get_module` + 内联查表）
        let skins = bus.borrow().graphics(crate::graphwar_graphics_manager::GraphicsKind::Skin);
        let faces = bus.borrow().graphics(crate::graphwar_graphics_manager::GraphicsKind::Face);
        let hats = bus.borrow().graphics(crate::graphwar_graphics_manager::GraphicsKind::Hat);
        let mut looks: BTreeMap<i64, EntityLook> = BTreeMap::new();
        for (id, name) in skins {
            looks.entry(i64::from(id)).or_insert_with(EntityLook::default_look).skin = name;
        }
        for (id, name) in faces {
            looks.entry(i64::from(id)).or_insert_with(EntityLook::default_look).face = name;
        }
        for (id, name) in hats {
            looks.entry(i64::from(id)).or_insert_with(EntityLook::default_look).hat = name;
        }
        for (id, look) in looks {
            let changed = self.entities.get(&id).is_some_and(|entity| entity.look != look);
            if changed {
                self.apply_look(id, look);
                self.kernel_graphics_applied += 1;
            }
        }

        // ④ 每帧末尾清脏（原版 `process` x86 `0x4b5409` `mov byte [rbx+0x108],0`）——
        //    标志只活到"这一帧处理完"，所以 `kernel_dirty()` 读的是"上一次 pump 之后有没有新事件"。
        self.kernel_dirty = false;
        self.kernel_pulls += 1;
        self.base_mut().queue_redraw();
        mine
    }

    /// 摆虚拟时钟（`V` = 原版 `draw` 里 `0x4b2e10 call 0x519530` 那个读数）。
    ///
    /// **我方接线口**（同 `crate::graphwar_plane` 的 `set_fractional_tick`）：
    /// 容器里那个 `GraphwarTickHandler` 的基准是 `(0, 0)`，真读数会是 epoch 量级；
    /// 验收要可复现的角度就必须能把时钟摆到指定读数。`NaN` = 恢复读 tick handler。
    #[func]
    fn kernel_set_clock(&mut self, tick: f64) -> bool {
        let Some(bus) = crate::_scaffold::root_wiring::kernel_bus() else {
            return false;
        };
        bus.borrow_mut()
            .set_clock(if tick.is_nan() { None } else { Some(tick) });
        true
    }

    /// 时钟读数来自哪儿（`"override"` / `"tick_handler"` / `"none"`）。
    #[func]
    fn kernel_clock_source(&mut self) -> GString {
        match crate::_scaffold::root_wiring::kernel_bus() {
            Some(bus) => {
                let source = bus.borrow().clock_source();
                GString::from(source)
            }
            None => GString::from("none"),
        }
    }

    /// 原版的"脏"标志 `+0x108`（六条订阅闭包唯一会写的那一格）。
    #[func]
    fn kernel_dirty(&self) -> bool {
        self.kernel_dirty
    }

    /// `kernel_subscribe()` 真的订上去几条（原版 = 6）。
    #[func]
    fn kernel_subscriptions(&self) -> i64 {
        self.kernel_subscriptions
    }

    /// `kernel_pump()` 被调过几次。
    #[func]
    fn kernel_pumps(&self) -> i64 {
        self.kernel_pumps
    }

    /// 累计**投递给本类**的订阅事件条数。
    #[func]
    fn kernel_events(&self) -> i64 {
        self.kernel_events
    }

    /// 累计"因为脏了而回表里拉"的次数。
    #[func]
    fn kernel_pulls(&self) -> i64 {
        self.kernel_pulls
    }

    /// 累计从位置表里拉到的条目数（每次拉累加这个 ID 的总条数）。
    #[func]
    fn kernel_pulled(&self) -> i64 {
        self.kernel_pulled
    }

    /// 累计因为外观表变了而重贴图的实体数。
    #[func]
    fn kernel_graphics_applied(&self) -> i64 {
        self.kernel_graphics_applied
    }

    /// 最近若干次投递的事件判别值（按投递顺序，最多保留 64 条）。
    #[func]
    fn kernel_last_tags(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        for tag in self.kernel_last_tags.iter().rev().take(64).rev() {
            out.push(*tag);
        }
        out
    }
}

// ---------------------------------------------------------------------------
// 5. 单测（**不碰引擎**：只测「这个类用的是哪份常量/哪份算式」）
// ---------------------------------------------------------------------------
//
// 真正的验收在 `client/tools/entity_drawer_check.gd`（headless，真引擎）。
// 这里只钉住"类里没有第二份算术"这件事——它把 GDScript 侧手算的期望值也提前钉在 Rust 里，
// 两边对不上时至少有一边会红。

#[cfg(test)]
mod tests {
    use super::*;

    /// 默认外观 = `GraphwarPlayerConfig::new` 那三条字面量（arm64 `0x39152c..0x3915a4`）。
    ///
    /// 真机节点树 dump 里皮肤正好是 `res://skins/yellow.svg`（`docs/16-client.md` §2.1.10）。
    /// 这条测试钉住"我们没换成别的默认值"。
    #[test]
    fn default_look_is_the_player_config_triple() {
        let look = EntityLook::default_look();
        assert_eq!(look.skin, "yellow");
        assert_eq!(look.face, "regular_eyes");
        assert_eq!(look.hat, "soldier_helmet");
        // 三个名字**必须**在 `GraphwarTextureLoader` 的三张表里（否则一上手就退化）
        assert!(crate::graphwar_texture_loader::SKINS.contains(&look.skin.as_str()));
        assert!(crate::graphwar_texture_loader::FACES.contains(&look.face.as_str()));
        assert!(crate::graphwar_texture_loader::HATS.contains(&look.hat.as_str()));
    }

    /// 资产路径换算：`res://skins/yellow.svg` → `res://assets/skins/yellow.ctex`（+ 三个备选）。
    #[test]
    fn asset_candidates_only_swap_the_extension() {
        let got = asset_candidates(DEFAULT_ASSETS_ROOT, "res://skins/yellow.svg");
        assert_eq!(got.len(), TEXTURE_EXTS.len());
        assert_eq!(got[0], "res://assets/skins/yellow.ctex");
        assert_eq!(got[1], "res://assets/skins/yellow.png");
        assert_eq!(got[2], "res://assets/skins/yellow.webp");
        assert_eq!(got[3], "res://assets/skins/yellow.svg");
        // 目录与名字一个字不改（原版表的 119 条是证据，换算层不许"顺手修"）
        for c in &got {
            assert!(c.starts_with("res://assets/skins/yellow."), "{c}");
        }
        // 资产根可换（验收脚本用空串模拟"没有 assets 的机器"）
        assert_eq!(
            asset_candidates("", "res://faces/no_face.svg")[0],
            "/faces/no_face.ctex"
        );
    }

    /// 三张表里的 **68** 个名字（23 皮肤 + 17 脸 + 28 帽子）都能换算出一组候选路径。
    ///
    /// 名字表在 `src/graphwar_texture_loader.rs`（原版 `.rodata` 逐条抠的），本文件不复制。
    #[test]
    fn every_table_name_maps_to_candidates() {
        use crate::graphwar_texture_loader::{path_of, TextureKind, FACES, HATS, SKINS};
        for name in SKINS {
            let c = asset_candidates(DEFAULT_ASSETS_ROOT, &path_of(TextureKind::Skin, name));
            assert_eq!(c.len(), TEXTURE_EXTS.len());
            assert!(c[0].starts_with("res://assets/skins/"), "{name}: {}", c[0]);
        }
        for name in FACES {
            let c = asset_candidates(DEFAULT_ASSETS_ROOT, &path_of(TextureKind::Face, name));
            assert!(c[0].starts_with("res://assets/faces/"), "{name}: {}", c[0]);
        }
        for name in HATS {
            let c = asset_candidates(DEFAULT_ASSETS_ROOT, &path_of(TextureKind::Hat, name));
            assert!(c[0].starts_with("res://assets/hats/"), "{name}: {}", c[0]);
        }
        assert_eq!(SKINS.len() + FACES.len() + HATS.len(), 68);
    }

    /// 三张 sprite 各对应 loader 的一张表；名字标签没有表。
    #[test]
    fn texture_kind_matches_the_three_loader_tables() {
        assert_eq!(texture_kind(EntityChildNode::SkinSprite), Some(TextureKind::Skin));
        assert_eq!(texture_kind(EntityChildNode::FaceSprite), Some(TextureKind::Face));
        assert_eq!(texture_kind(EntityChildNode::HatSprite), Some(TextureKind::Hat));
        assert_eq!(texture_kind(EntityChildNode::NameLabel), None);
        // 缓存键要带种类：`bot_0` 在 skins 与 faces 两张表里都有，光用名字会串表。
        for kind in entity_drawer::ENTITY_CHILD_NODES.iter().filter(|k| k.is_sprite()) {
            let look = EntityLook::default_look();
            assert!(look.name_for(*kind).is_some(), "{kind:?} 应该有名字");
        }
        assert_eq!(EntityLook::default_look().name_for(EntityChildNode::NameLabel), None);
    }

    /// 子节点顺序：前三个是 sprite，最后一个是名字标签（原版 `ENTITY_CHILD_NODES`）。
    #[test]
    fn child_node_order_is_three_sprites_then_label() {
        let kinds = entity_drawer::ENTITY_CHILD_NODES;
        assert_eq!(kinds.len(), 4);
        assert_eq!(LAYER_COLORS.len(), 3, "三层贴图各有颜色");
        for (i, kind) in kinds.iter().enumerate() {
            assert_eq!(
                kind.is_sprite(),
                i < 3,
                "第 {i} 个应是 {:?}",
                if i < 3 { "sprite" } else { "名字标签" }
            );
            assert_eq!(kind.is_sprite(), kind.texture_method().is_some());
        }
        assert_eq!(kinds[3], EntityChildNode::NameLabel);
    }

    /// 三层贴图的颜色**互不相同**（不然验收脚本里"三个 sprite 贴图不同"就没意义）。
    #[test]
    fn layer_colors_are_distinct_and_cover_all_sprites() {
        let mut seen = std::collections::BTreeSet::new();
        for kind in entity_drawer::ENTITY_CHILD_NODES.iter().filter(|k| k.is_sprite()) {
            let method = kind.texture_method().expect("sprite 一定有贴图方法名");
            let color = layer_color(method);
            // `color` 是 f32 元组，转成整数键比较。
            let key = [
                (color.0 * 1000.0) as i64,
                (color.1 * 1000.0) as i64,
                (color.2 * 1000.0) as i64,
            ];
            assert!(seen.insert(key), "{method} 的颜色与别人重复");
        }
        assert_eq!(seen.len(), 3);
    }

    /// `relayout` 用的算式与 GDScript 侧手算的期望值一致：**这是那个节点验收脚本的 Rust 版**。
    ///
    /// 控件 `500×300`、队伍色 `0x000000ff`（不翻面）、贴图宽 `8`、棋盘 `(5, 5)`：
    /// `k = 500/50 = 10`、`unit = 128/8 = 16`
    /// ⇒ `position = (250 + 1·10·5, 150 − 10·5) = (300, 100)`
    /// ⇒ `scale = ((1·10/60)·16, (10/−60)·16) = (160/60, −160/60) = (2.6667, −2.6667)`、`flip_h = true`。
    /// ⚠️ **2026-11-26 更正**：旧期望是 `(16/60, −160/60)` —— x 分量漏了 `k`（复原错误，
    /// 见 `src/entity_drawer.rs::sprite_transform` 的"2026-11-26 更正"段与 `docs/06-verification.md` (6-58)）。
    /// 本条在 `--features gdext-bindings` 下才编译，所以默认 `cargo test` 抓不到它。
    #[test]
    fn sprite_transform_matches_the_hand_computed_expectation() {
        let t = entity_drawer::sprite_transform(
            BoardVec2::new(500.0, 300.0),
            DEFAULT_TEAM_COLOR as u32,
            8,
            5.0,
            5.0,
        );
        assert!((t.position.x - 300.0).abs() < 1e-4, "x={}", t.position.x);
        assert!((t.position.y - 100.0).abs() < 1e-4, "y={}", t.position.y);
        assert!((t.scale.x - 160.0 / 60.0).abs() < 1e-6, "sx={}", t.scale.x);
        assert!((t.scale.y + 160.0 / 60.0).abs() < 1e-6, "sy={}", t.scale.y);
        // 同一张贴图等比：两分量绝对值相等（旧公式下二者差 10 倍）
        assert!((t.scale.x.abs() - t.scale.y.abs()).abs() < 1e-6);
        assert!(t.flip_h, "x > 0 ⇒ flip_h");
    }

    /// 默认队伍色不许翻面（验收脚本靠这一点手算位置）。
    #[test]
    fn default_team_color_does_not_mirror() {
        assert!(!entity_drawer::team_mirror(DEFAULT_TEAM_COLOR as u32));
        assert_eq!(
            entity_drawer::team_mirror_sign(DEFAULT_TEAM_COLOR as u32),
            1.0
        );
        // 绿色队伍（`g` 置位且 `r` 不置位）⇒ 翻面。判据见 `entity_drawer::team_mirror`。
        assert!(entity_drawer::team_mirror(0x0000_ff00));
        assert_eq!(entity_drawer::team_mirror_sign(0x0000_ff00), -1.0);
    }

    /// 死亡淡出：验收脚本要断言的三档（`0 → 1.0`、`30 → 0.5`、`>=60 → 0.0`）。
    #[test]
    fn death_alpha_three_reference_points() {
        assert_eq!(entity_drawer::death_alpha(0), 1.0);
        assert!((entity_drawer::death_alpha(30) - 0.5).abs() < 1e-12);
        assert_eq!(entity_drawer::death_alpha(60), 0.0);
        assert_eq!(entity_drawer::death_alpha(1000), 0.0);
    }

    /// 名字标签布局：直接用原版算式跑一遍，确认不会 panic 且位置在控件内。
    #[test]
    fn name_label_layout_stays_inside_the_control() {
        let layout = entity_drawer::name_label_layout(
            BoardVec2::new(120.0, 20.0), // 标签尺寸
            BoardVec2::new(100.0, 18.0), // 最小尺寸
            DEFAULT_TEAM_COLOR as u32,
            5.0,
            5.0,
            1.0,
        );
        assert!((0.0..=120.0).contains(&layout.position.x), "{:?}", layout);
        assert_eq!(layout.modulate.a, 1.0);
    }

    /// 准备圈的投影就是 sprite 那条投影（本文件**没有第二份**棋盘→像素算式）。
    ///
    /// 控件 `500×300`、不翻面、棋盘 `(5, 5)` ⇒ `k = 10` ⇒ `(250 + 50, 150 − 50) = (300, 100)`，
    /// 与 [`sprite_transform_matches_the_hand_computed_expectation`] 那两个数**必须一样**。
    #[test]
    fn ring_projection_reuses_the_sprite_projection() {
        let size = BoardVec2::new(500.0, 300.0);
        let center = ring_center_px(size, DEFAULT_TEAM_COLOR as u32, BoardVec2::new(5.0, 5.0));
        assert!((center.x - 300.0).abs() < 1e-4, "x={}", center.x);
        assert!((center.y - 100.0).abs() < 1e-4, "y={}", center.y);
        assert!((ring_canvas_scale(size) - 10.0).abs() < 1e-9);
    }

    /// 一具准备态士兵发 **6** 条图元：先 3 段弧（`Arc`）、再 3 个箭头（`Polygon`），
    /// 且弧的实参就是 `docs/140` §2 的那几条立即数（10 折点 / 0.3 宽 / 关 AA / `∓H`）。
    ///
    /// 这条测试钉的是"脚手架**没有**偷偷改算术"：它把
    /// [`entity_drawer::entity_primitives`] 原样跑一遍，逐条对形参。
    #[test]
    fn ring_issues_three_arcs_then_three_arrows_with_the_immediate_values() {
        let input = entity_drawer::EntityRingInput {
            center: BoardVec2::new(5.0, 5.0),
            pos_radius: 2.0,
            v: 0.0,
            base: None,
            color: entity_drawer::Color::from_packed_rgb(0x0068_7d),
        };
        let prims = entity_drawer::entity_primitives(input);
        assert_eq!(prims.len(), RING_PRIMITIVES_PER_ENTITY);

        let h = entity_drawer::HALF_ANGLE_MIN_RAD; // base 查不到 ⇒ 恒 π/6
        let angles = entity_drawer::segment_angles(0.0);
        let radius = entity_drawer::drawn_radius(2.0);

        for (i, prim) in prims.iter().enumerate() {
            match prim {
                entity_drawer::Primitive::Polygon { points, colors } => {
                    assert!(i >= 3, "回跳后才绘制箭头，i={i}");
                    assert_eq!(points.len(), 3);
                    assert_eq!(colors.len(), 3, "同一个颜色 3 份（0x4b9c19/0x4b9c3c/0x4b9c5c）");
                    // 尖端在 `r` 上、底边两点在 `r + 0.5` 上
                    let d0 = (points[0].x - 5.0).hypot(points[0].y - 5.0);
                    let d1 = (points[1].x - 5.0).hypot(points[1].y - 5.0);
                    assert!((d0 - radius).abs() < 1e-12, "d0={d0} r={radius}");
                    assert!(
                        (d1 - (radius + entity_drawer::ARROW_RADIUS_DELTA)).abs() < 1e-12,
                        "d1={d1}"
                    );
                }
                entity_drawer::Primitive::Arc {
                    radius: r,
                    start_angle,
                    end_angle,
                    point_count,
                    width,
                    antialiased,
                    ..
                } => {
                    assert!(i < 3, "先绘制弧，i={i}");
                    assert_eq!(*point_count, entity_drawer::ARC_POINT_COUNT); // 10
                    assert_eq!(*width, entity_drawer::ARC_WIDTH as f64); // 0.3f32 加宽
                    assert!(!*antialiased); // 关 AA
                    assert_eq!(*r, radius); // f32(pos_radius) × 1.5f32
                    let a = angles[i];
                    assert_eq!(*start_angle, a - h); // subsd @0x4b3620
                    assert_eq!(*end_angle, a + h); // addsd @0x4b362c
                }
            }
        }
    }

    /// 闭合态封顶：`V` 再大，`H` 也只到 `1.0733774899765125`（≈61.5°，单段 123°）。
    #[test]
    fn closed_ring_caps_at_the_documented_half_angle() {
        assert_eq!(
            entity_drawer::half_angle(60.0, Some(0.0)),
            entity_drawer::HALF_ANGLE_MAX_RAD
        );
        // 张开：`V == base` ⇒ H 就是 π/6（单段 60°）
        assert_eq!(
            entity_drawer::half_angle(0.0, Some(0.0)),
            entity_drawer::HALF_ANGLE_MIN_RAD
        );
    }

    /// 通道订阅的那 6 条事件 = `ready` 里那 6 个名字（`0x1c2a95..`），判别值逐条对上。
    ///
    /// 这条把**名字**（`.rodata` 原文，`entity_drawer::READY_EVENTS`）与**判别值**
    /// （`0x3d38f0` 解出来的 `src/events.rs`）钉在一起——两边任何一边改了这里就红。
    #[test]
    fn kernel_events_are_the_six_ready_names() {
        let tags: Vec<u16> = entity_drawer::READY_EVENTS
            .iter()
            .map(|name| {
                crate::events::Event::from_dispatch_name(name)
                    .unwrap_or_else(|| panic!("{name} 不在 0x3d38f0 的派发表里"))
                    .wire_tag()
            })
            .collect();
        assert_eq!(tags, vec![26, 27, 14, 51, 53, 55], "pos/life/removed/skin/face/hat");
        for tag in tags {
            assert!(EntityDrawer::is_kernel_event(tag), "tag {tag} 应被认成订阅事件");
        }
        // 反例：`TurnInfo`(43) 不在那 6 条里（原版 `ready` 里也没有它）
        assert!(!EntityDrawer::is_kernel_event(43));
    }

    // -----------------------------------------------------------------------
    // T102：四个 `get_entity_*` 落码时钉住的**反汇编事实**
    // -----------------------------------------------------------------------
    //
    // 期望值**全部来自 `addr_probe.py dis` 的指令**（`docs/06-verification.md` (6-148.4) 附了逐条指令），
    // 不是来自我方实现的输出（`AGENTS.md` §0.5）。

    /// 三个 sprite getter 的表偏移：**步长恰 0x30**、`cmp` 立即数恰 = 块起点 + 0x18。
    ///
    /// 这两条一起才说明"三个函数是同一段源码的三份实例、只差读哪张表"：
    /// 若某个函数读的是**另一类**字段（例如 8 B 的 `Gd` 槽），步长就不会是 0x30。
    #[test]
    fn getter_name_map_offsets_step_by_hashmap_size() {
        let rows = entity_drawer::ENTITY_GETTER_NAME_MAP_OFFSETS;
        // 层序与原版调用序一致（skin → face → hat，`docs/16` §21.5）
        assert_eq!(
            rows.map(|r| r.3),
            [
                EntityChildNode::SkinSprite,
                EntityChildNode::FaceSprite,
                EntityChildNode::HatSprite
            ]
        );
        // `HashMap<u32, String>` = 48 B ⇒ 三张表相邻
        assert_eq!(rows[1].1 - rows[0].1, 0x30, "face 表应紧跟 skin 表");
        assert_eq!(rows[2].1 - rows[1].1, 0x30, "hat 表应紧跟 face 表");
        // 指令里的 `cmp qword ptr [rsi+imm],0`：imm 恒 = 块起点 + 0x18
        for (name, base, imm, _kind) in rows {
            assert_eq!(imm, base + 0x18, "{name} 的 cmp 立即数应 = 表起点 + 0x18");
        }
        // 实测值（逐位，`addr_probe.py dis 0x4bb6b0 / 0x4bb0a0 / 0x4b9e70`）
        assert_eq!(rows[0].2, 0x60, "skin 的 cmp 立即数（0x4bb6b0）");
        assert_eq!(rows[1].2, 0x90, "face 的 cmp 立即数（0x4bb0a0）");
        assert_eq!(rows[2].2, 0xc0, "hat 的 cmp 立即数（0x4b9e70）");
    }

    /// 第 4 张表（名字标签）的块起点 = 帽子那张 + 0x30；`cmp` 立即数 = 起点 + 0x18。
    ///
    /// 逐位：`addr_probe.py dis 0x4ba4a0` 里出现 `[rsi+0xd8]` 与 `[rsi+0xf0]` 两个立即数。
    #[test]
    fn name_label_map_is_the_fourth_hashmap() {
        let hat_base = entity_drawer::ENTITY_GETTER_NAME_MAP_OFFSETS[2].1;
        let label_base = entity_drawer::ENTITY_GETTER_NAME_LABEL_MAP_BASE;
        assert_eq!(label_base, hat_base + 0x30, "第 4 张表紧跟帽子表");
        assert_eq!(label_base, 0xd8, "0x4ba4a0 里的 [rsi+0xd8]");
        assert_eq!(
            entity_drawer::ENTITY_GETTER_NAME_LABEL_CMP_IMMEDIATE,
            label_base + 0x18,
            "0x4ba4a0 里的 [rsi+0xf0]"
        );
    }

    /// 建节点的三个引擎调用 + 实参常量：`set_texture_filter(4)` → `set_flip_v(true)` → `add_child`。
    ///
    /// 槽→thunk→(类名,方法名) 三对字面量是**逐位**（`docs/06-verification.md` (6-148.2) 的 C2 自校验）；
    /// 实参 `4` / `true` 是 arm64 `0x4bfe10` / `0x4bfe30` 的立即数（**观测**）。
    #[test]
    fn getter_creation_path_is_three_engine_calls() {
        let calls = entity_drawer::ENTITY_GETTER_ENGINE_CALLS;
        assert_eq!(calls.map(|c| c.0), ["set_texture_filter", "set_flip_v", "add_child"]);
        assert_eq!(calls.map(|c| c.2), ["CanvasItem", "Sprite2D", "Node"]);
        // 槽号是 `.got` 里的偏移（逐位）
        assert_eq!(calls.map(|c| c.1), [0x9bc0b8, 0x9bc0c0, 0x9bb260]);
        // 实参常量的真值（同一份 `.rodata`/立即数）
        assert_eq!(entity_drawer::SPRITE_TEXTURE_FILTER, 4);
        assert!(entity_drawer::SPRITE_FLIP_V);
    }

    /// 层 → 下标映射与 `ENTITY_CHILD_NODES` 的声明序一致；名字标签不是 sprite。
    ///
    /// 每个 getter 的下标和原版四张表的顺序一致。
    #[test]
    fn sprite_index_mirrors_child_node_order() {
        let sprites: Vec<EntityChildNode> = entity_drawer::ENTITY_CHILD_NODES
            .iter()
            .copied()
            .filter(|k| k.is_sprite())
            .collect();
        assert_eq!(sprites.len(), 3);
        for (expected, kind) in sprites.iter().enumerate() {
            assert_eq!(kind.sprite_index(), Some(expected), "{kind:?} 的下标");
        }
        assert_eq!(EntityChildNode::NameLabel.sprite_index(), None);
        // `texture_method` 与 `sprite_index` 必须同进同退（三层都有贴图方法、标签都没有）
        for kind in entity_drawer::ENTITY_CHILD_NODES {
            assert_eq!(kind.is_sprite(), kind.texture_method().is_some());
            assert_eq!(kind.is_sprite(), kind.sprite_index().is_some());
        }
    }
}
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;
