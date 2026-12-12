//! `graphwar_long_press_animation` —— 原版 `src/graphwar_long_press_animation.rs` 的还原
//!
//! 按 `AGENTS.md` §0：目标是**还原源码**，不是"写得像"。每个条目都能指到
//! **反汇编地址**或**符号表真名**；指不到的写 `未知` 并说明缺什么证据。
//!
//! **地址口径**：本节所有地址一律是 **ELF 虚地址**（`objdump` 口径）；
//! Ghidra/REA 地址 = 本值 + `0x100000`（只加一次）。
//!
//! ## 0. 这个模块是什么（一句话 + 证据档）
//!
//! `GraphwarLongPressAnimation` 是一个 `Control` 子类（`IControl`，见
//! [`TRAIT_IMPLS`]），**只有一个虚函数 `draw`**：它读自己的启动时刻，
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
//! ## 2. **2.0.60 只剩 `draw`**（更正 `docs/02-module-map.md` §18.5 C 表）
//!
//! §18.5 的 C 表（用 **2024** 未 strip 构建的符号表生成）给本模块记了
//! `draw, process, ready, start, stop` 五个方法。**2.0.60 的 arm64 `.symtab` 里
//! 只有 `draw`**（按 `graphwar_long_press_animation` 全长搜索，`start`/`stop`/
//! `ready`/`process` 一个都没有）。本节一律以 2.0.60 为准。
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
//! 长按句柄从何处装入以及谁持续触发重绘，均不能由模拟输入推出。

/// 原版函数表的一行（地址一律 **ELF 虚地址**）。
#[derive(Debug, Clone, Copy)]
pub struct OrigFn {
    /// 名字。游戏侧用真名，样板用「样板 + 锚行」描述。
    pub name: &'static str,
    /// x86-64 2.0.60 的 ELF 虚地址。
    pub vaddr: u32,
    /// 函数体字节数。
    pub size: u32,
    /// 该函数引用的 `src/graphwar_long_press_animation.rs` 锚（`line:col`）。
    pub anchors: &'static [(u32, u32)],
    /// 定名依据。
    pub evidence: &'static str,
}

/// `draw` 的地址（**唯一锚**：`src/graphwar_long_press_animation.rs:52:55`）。
pub const DRAW: OrigFn = OrigFn {
    name: "<GraphwarLongPressAnimation as IControl>::draw",
    vaddr: 0x4d8100,
    size: 1232,
    anchors: &[(52, 55), (52, 86), (53, 56), (53, 87)],
    evidence: "name_to_addr.tsv 唯一锚 + 本仓库 Location 复算；arm64 同名符号 980 B",
};

/// 本模块 7 个引用 panic 锚的 x86 函数（1 个是 `draw`，6 个是 gdext 样板）。
pub const ORIG_FUNCS: &[OrigFn] = &[
    DRAW,
    OrigFn {
        name: "样板：derive(GodotClass) 生成（`class_id`/`__registration_storage` 一类）",
        vaddr: 0x4bd430,
        size: 544,
        anchors: &[(10, 10)],
        evidence: "锚 10:10 与 graphwar_button 的 14:10 同构（结构体定义行）",
    },
    OrigFn {
        name: "样板：`#[godot_api]` 生成（17:1 组，4 个之一）",
        vaddr: 0x4bd650,
        size: 432,
        anchors: &[(17, 1)],
        evidence: "与 graphwar_button 的 83:1 四个函数同构",
    },
    OrigFn {
        name: "样板：`#[godot_api]` 生成（31:1，虚函数块）",
        vaddr: 0x4bd800,
        size: 592,
        anchors: &[(31, 1)],
        evidence: "与 graphwar_button 的 111:1 同构（592 B 也相同）",
    },
    OrigFn {
        name: "样板：`#[godot_api]` 生成（17:1 组，4 个之一）",
        vaddr: 0x4bda50,
        size: 432,
        anchors: &[(17, 1)],
        evidence: "同上",
    },
    OrigFn {
        name: "样板：`#[godot_api]` 生成（17:1 组，4 个之一）",
        vaddr: 0x4d7bc0,
        size: 384,
        anchors: &[(17, 1)],
        evidence: "同上",
    },
    OrigFn {
        name: "样板：`#[godot_api]` 生成（17:1 组，4 个之一）",
        vaddr: 0x4d7d40,
        size: 384,
        anchors: &[(17, 1)],
        evidence: "同上",
    },
];

/// 按地址查 [`ORIG_FUNCS`]。
pub fn orig_fn(vaddr: u32) -> Option<&'static OrigFn> {
    ORIG_FUNCS.iter().find(|f| f.vaddr == vaddr)
}

/// 同版本 arm64 2.0.60 `.symtab` 里属于本模块的条目（**只用于定名**）。
#[derive(Debug, Clone, Copy)]
pub struct ArmSym {
    /// demangle 后的完整符号名。
    pub name: &'static str,
    /// arm64 虚地址（**不是** x86 地址）。
    pub addr: u32,
    /// arm64 函数体字节数。
    pub size: u32,
}

/// 本模块在 arm64 2.0.60 里的符号。
pub const ARM64_SYMS: &[ArmSym] = &[
    ArmSym {
        name: "<GraphwarLongPressAnimation as IControl>::draw",
        addr: 0x4d44f4,
        size: 980,
    },
    ArmSym {
        name: "<GraphwarLongPressAnimation as GodotClass>::class_id",
        addr: 0x4be98c,
        size: 64,
    },
    ArmSym {
        name: "<GraphwarLongPressAnimation as UserClass>::__default_virtual_call::virtual_fn",
        addr: 0x4be8f0,
        size: 156,
    },
    ArmSym {
        name: "<GraphwarLongPressAnimation as ImplementsGodotApi>::__register_methods",
        addr: 0x4d4000,
        size: 400,
    },
    ArmSym {
        name: "<GraphwarLongPressAnimation as ImplementsGodotApi>::__register_constants",
        addr: 0x4d4190,
        size: 400,
    },
    ArmSym {
        name: "GraphwarLongPressAnimation::__registration_storage::STORAGE",
        addr: 0x8b4330,
        size: 56,
    },
];

/// 按名字查 [`ARM64_SYMS`]（后缀匹配）。
pub fn arm_sym(name: &str) -> Option<&'static ArmSym> {
    ARM64_SYMS.iter().find(|s| s.name.ends_with(name))
}

/// `GraphwarLongPressAnimation` 实现的 gdext trait。
///
/// 只有 `IControl`（**不是** `IButton`）⇒ 它是 `Control` 的直接子类，
/// 不继承 `BaseButton` 的虚函数。
pub const TRAIT_IMPLS: &[&str] = &["IControl", "GodotClass", "ImplementsGodotVirtual"];

/// 类名（Godot 侧注册名）。
pub const CLASS: &str = "GraphwarLongPressAnimation";

/// `.rodata` 中类名的地址。
pub const CLASS_NAME_VADDR: u32 = 0x1c4319;

/// 类名的字节长度（`(ptr,len)` 自校验：`0x4ff520` 的 `mov len,26`）。
pub const CLASS_NAME_LEN: u8 = 26;

/// 返回类名 `&str` 的两个小函数（各 64 字节）。
pub const CLASS_NAME_FNS: &[u32] = &[0x4ff520, 0x4ffeb0];

/// 本模块的 7 个 panic 锚：`(源码位置, line, col, 引用它的 x86 函数)`。
///
/// `draw` 的 4 个锚**两两成对**：`:52:55`+`:52:86`、`:53:56`+`:53:87`
/// ⇒ 源码第 52、53 行各有两个 `.expect()`。
pub const SRC_ANCHORS: &[(&str, u32, u32, &[u32])] = &[
    ("src/graphwar_long_press_animation.rs:10:10", 10, 10, &[0x4bd430]),
    (
        "src/graphwar_long_press_animation.rs:17:1",
        17,
        1,
        &[0x4bd650, 0x4bda50, 0x4d7bc0, 0x4d7d40],
    ),
    ("src/graphwar_long_press_animation.rs:31:1", 31, 1, &[0x4bd800]),
    ("src/graphwar_long_press_animation.rs:52:55", 52, 55, &[0x4d8100]),
    ("src/graphwar_long_press_animation.rs:52:86", 52, 86, &[0x4d8100]),
    ("src/graphwar_long_press_animation.rs:53:56", 53, 56, &[0x4d8100]),
    ("src/graphwar_long_press_animation.rs:53:87", 53, 87, &[0x4d8100]),
];

/// 1 秒 = `1_000_000_000` ns（`divsd 1e9` @ `0x19eff8`；哨兵 `0x3b9aca00`）。
pub const NANOS_PER_SEC: u32 = 1_000_000_000;

/// 「没在动画」哨兵：`nanos = 1e9`（`0x4d8110` 的 `cmp eax,0x3b9aca00`）。
pub const SENTINEL_NANOS: u32 = NANOS_PER_SEC;

/// 角速度：`elapsed * 4π`（`0x4d8407`/`0x4d840b`/`0x4d840f` 的 ×2、×2、×π）。
pub const SPIN_RATE: f64 = 4.0 * std::f64::consts::PI;

/// 结束阈值：`2π`（`0x19fab8`，`0x4d8503` 的 `ucomisd`）。
pub const SPIN_LIMIT: f64 = std::f64::consts::TAU;

/// 动画时长（秒）：`SPIN_LIMIT / SPIN_RATE = 0.5`。
///
/// 与 `GraphwarButton` 的长按阈值 500 ms 数值相同〔推断：同一个常量〕。
pub const SPIN_DURATION_SECS: f64 = 0.5;

/// `.rodata` 里被 `draw` 读到的常量：`(值, 地址, 指令)`。
///
/// 前四个在 `.rodata` 里是 **f32**（`divss`/`mulss` 用），所以这里记的是
/// 把该 f32 **原样加宽**到 f64 的值（`0.2f32` ≠ `0.2f64`，差 3e-9）；
/// 后三个是 f64。改一个就等于宣称二进制变了。
pub const DRAW_CONSTS: &[(f64, u32, &str)] = &[
    (3.0, 0x1bb2b8, "0x4d82b2 `divss`：s1 / 3.0"),
    (10.0, 0x1b9530, "0x4d82c0 `divss`：s0 / 10.0"),
    (0.5, 0x1ba128, "0x4d82d6 `mulss`：s1 * 0.5"),
    (0.200_000_002_980_232_24, 0x1ba598, "0x4d8423 `movss`：0.2f32（相位差）"),
    (1e9, 0x19eff8, "0x4d83fb `divsd`：nanos → 秒"),
    (std::f64::consts::PI, 0x19fdc8, "0x4d840f `mulsd`"),
    (std::f64::consts::TAU, 0x19fab8, "0x4d8503 `ucomisd`：结束判定"),
];

/// 一个 `Color`（Godot 的 RGBA 四 float）。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Color {
    /// 红。
    pub r: f32,
    /// 绿。
    pub g: f32,
    /// 蓝。
    pub b: f32,
    /// 透明度。
    pub a: f32,
}

impl Color {
    /// 第 1 次绘制的颜色：`.rodata` `0x19cf70` = `{0,0,0,1}`（黑）。
    pub const BLACK: Color = Color {
        r: 0.0,
        g: 0.0,
        b: 0.0,
        a: 1.0,
    };
    /// 第 2 次绘制的颜色：`.rodata` `0x19ed00` = `{1,1,1,1}`（白）。
    pub const WHITE: Color = Color {
        r: 1.0,
        g: 1.0,
        b: 1.0,
        a: 1.0,
    };
}

/// 第 1 次绘制的颜色常量地址。
pub const COLOR_BLACK_VADDR: u32 = 0x19cf70;
/// 第 2 次绘制的颜色常量地址。
pub const COLOR_WHITE_VADDR: u32 = 0x19ed00;

/// 一次 `CanvasItem::draw_arc` 调用的实参（`call *[0x9bc020]`，见 §4）。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct DrawCall {
    /// `xmm0`。
    pub xmm0: f32,
    /// `xmm1`。
    pub xmm1: f32,
    /// `xmm2`。
    pub xmm2: f32,
    /// `xmm3`。
    pub xmm3: f32,
    /// `xmm4`。
    pub xmm4: f32,
    /// `xmm5`。
    pub xmm5: f32,
    /// `rdx` 指向的颜色。
    pub color: Color,
    /// `esi`（两次都是 `0x1e`）。
    pub esi: u32,
    /// `ecx`（两次都是 `0`）。
    pub ecx: u32,
}

/// 本模块的动画状态：`+0x18`（secs）/ `+0x20`（nanos）。
///
/// 初值由 `GraphwarButton::init`/`button_up` 写哨兵；
/// `GraphwarButton::button_down` 写 `Instant::now()`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SpinState {
    /// `[+0x18]`。
    pub secs: u64,
    /// `[+0x20]`。
    pub nanos: u32,
}

impl SpinState {
    /// 没在动画时的状态（`nanos == 1e9`）。
    pub const STOPPED: SpinState = SpinState {
        secs: 0,
        nanos: SENTINEL_NANOS,
    };

    /// 由 `button_down` 写入的启动时刻。
    pub const fn started(secs: u64, nanos: u32) -> SpinState {
        SpinState { secs, nanos }
    }

    /// `draw` 的第一条判定（`0x4d8110`）：`nanos == 1e9` ⇒ 直接返回。
    pub const fn is_running(self) -> bool {
        self.nanos != SENTINEL_NANOS
    }

    /// `draw` 的收尾（`0x4d850d`）：只写 nanos。
    pub const fn stopped(self) -> SpinState {
        SpinState {
            secs: self.secs,
            nanos: SENTINEL_NANOS,
        }
    }
}

/// `Instant::elapsed()`（`call *[0x9bafe8]` @ `0x4d83a0`）的等价算术。
///
/// 原版把 `(double)nanos / 1e9 + (double)secs` 算成秒（`0x4d83fb`–`0x4d8403`）。
pub fn elapsed_secs(start: SpinState, now_secs: u64, now_nanos: u32) -> f64 {
    // Instant::elapsed() 先得到规范化 Duration，再做 secs + nanos / 1e9。
    // 直接在 f64 上减去未借位的纳秒分量，会在 500 ms 边界附近发生偏移。
    use std::time::Duration;
    Duration::new(now_secs, now_nanos)
        .saturating_sub(Duration::new(start.secs, start.nanos))
        .as_secs_f64()
}

/// 旋转角：`elapsed * 4π`（`0x4d8407` ×2、`0x4d840b` ×2、`0x4d840f` ×π）。
pub fn spin_angle(elapsed: f64) -> f64 {
    elapsed * SPIN_RATE
}

/// 是否该结束（`0x4d8503` 的 `ucomisd angle, 2π` + `jbe`）。
pub fn is_finished(angle: f64) -> bool {
    angle > SPIN_LIMIT
}

/// `draw` 的几何（§4 的算式，逐条对照指令）。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Geometry {
    /// 两次绘制共用的 `xmm0`（`v8`，带方向的那一项）。
    pub v8: f32,
    /// 两次绘制共用的 `xmm1`（`y = p1 + s1 * 0.5`）。
    pub y: f32,
    /// `v10 = s1 * 0.5 - 0.5 * (s1 / 3)`（两次绘制共用 `xmm2`）。
    pub v10: f32,
    /// `s1 / 3`（第 2 次绘制的 `xmm5`）。
    pub v4c: f32,
    /// `0.5 * (s1 / 3)`（`v44`）。
    pub v44: f32,
    /// `s0 / 10`（`v48`）。
    pub v48: f32,
    /// `(float)(n / 2) > c` 这个分支条件本身。
    pub branch_positive: bool,
}

/// 按 §4 的算式算几何。`p` 和 `s` 取自父 Control，窗口宽度先做有符号整数除法。
pub fn geometry(p: (f32, f32), s: (f32, f32), window_width: i32, global_x: f32) -> Geometry {
    let (p0, p1) = p;
    let (s0, s1) = s;
    let v48 = s0 / 10.0;
    let v4c = s1 / 3.0;
    let v44 = 0.5 * v4c;
    let v10 = s1 * 0.5 - v44;
    let half_n = window_width / 2;
    let branch_positive = (half_n as f32) > global_x;
    let v8 = if branch_positive {
        p0 + (v48 + (v44 + (s0 + v10)))
    } else {
        p0 - (v48 + (v44 + v10))
    };
    Geometry {
        v8,
        y: p1 + s1 * 0.5,
        v10,
        v4c,
        v44,
        v48,
        branch_positive,
    }
}

/// 一帧的绘制计划：`draw` 在「running」时恰画 2 次。
///
/// 直接对应 `0x4d8485`（黑）与 `0x4d84ed`（白）两处调用。
pub fn draw_plan(g: Geometry, angle: f32) -> [DrawCall; 2] {
    // 0x4d8431..0x4d8464。高度为零时原版也执行 0/0。
    let extra = 0.2 * g.v4c;
    let pad = extra / g.v10;
    [
        DrawCall {
            xmm0: g.v8,
            xmm1: g.y,
            xmm2: g.v10,
            xmm3: -pad,
            xmm4: angle + pad,
            xmm5: (extra + extra) + g.v4c,
            color: Color::BLACK,
            esi: 0x1e,
            ecx: 0,
        },
        DrawCall {
            xmm0: g.v8,
            xmm1: g.y,
            xmm2: g.v10,
            xmm3: 0.0,
            xmm4: angle,
            xmm5: g.v4c,
            color: Color::WHITE,
            esi: 0x1e,
            ecx: 0,
        },
    ]
}

/// 一帧 `draw` 的结果。
#[derive(Debug, Clone, PartialEq)]
pub enum Frame {
    /// `nanos == 1e9` ⇒ 什么都没画（`0x4d8115`）。
    Idle,
    /// 画了 2 次，且没到终点。
    Drawing([DrawCall; 2]),
    /// 画完这一帧后超时 ⇒ 调用方要把 `[+0x20]` 写成 1e9（`0x4d850d`）。
    Finished([DrawCall; 2]),
}

/// `draw` 的完整判据（纯逻辑版）。
///
/// 顺序与原版一致：先判 running（**在算任何东西之前**，`0x4d8110`），
/// 再算 elapsed/angle 并画 2 次，最后判是否该写哨兵（`0x4d8503`）。
pub fn draw_frame(state: SpinState, now_secs: u64, now_nanos: u32, g: Geometry) -> Frame {
    if !state.is_running() {
        return Frame::Idle;
    }
    let elapsed = elapsed_secs(state, now_secs, now_nanos);
    let plan = draw_plan(g, spin_angle(elapsed) as f32);
    if is_finished(spin_angle(elapsed)) {
        Frame::Finished(plan)
    } else {
        Frame::Drawing(plan)
    }
}


// ===========================================================================
// 原版方法体：原版 `GraphwarLongPressAnimation` 的 gdext 节点类（`Control` 子类）（T57 从 `src/graphwar_long_press_animation.rs` 搬回）
// ===========================================================================
#[cfg(feature = "gdext-bindings")]
mod node_class {
//! `draw` 唯一业务入口对应 `0x4d8100`。与原版一样，只在绘制时采样经过的时间。
//! 同一个 `Instant` 来自按钮的第二次读钟。`press`、`advance` 与计数器均为场景验收口。
//! 原版真实父节点的两次解包分别锚定 `:52:55/:52:86` 和 `:53:56/:53:87`。

use std::time::Instant;

use godot::classes::{Control, DisplayServer, IControl};
use godot::prelude::*;

use crate::graphwar_long_press_animation::{
    self as lpa, Color as FxColor, DrawCall, Frame, SpinState,
};

/// 把纯逻辑的 `Color`（RGBA 四个 f32）搬成 Godot 的 `Color`。
fn color_of(c: FxColor) -> Color {
    Color::from_rgba(c.r, c.g, c.b, c.a)
}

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
fn arc_args(call: &DrawCall) -> ((f32, f32), f32, f32, f32, i32, FxColor, f32, bool) {
    (
        (call.xmm0, call.xmm1),
        call.xmm2,
        call.xmm3,
        call.xmm4,
        call.esi as i32,
        call.color,
        call.xmm5,
        call.ecx != 0,
    )
}

/// 把累加的秒数拆成 `(secs, nanos)`：原版的 `Instant` 是 `(u64 secs, u32 nanos)` 两个字段
/// （`+0x18` / `+0x20`），纯逻辑的 `elapsed_secs` 也按这个形状吃参数。
///
/// 用 `floor` 而不是 `as`：负数 `as u64` 会饱和成 0，而 `floor` 之后再夹一次更直白。
fn split_secs(elapsed: f64) -> (u64, u32) {
    if !(elapsed > 0.0) {
        return (0, 0);
    }
    let secs = elapsed.floor();
    let frac = elapsed - secs;
    let nanos = (frac * f64::from(lpa::NANOS_PER_SEC)).round();
    let nanos = nanos.clamp(0.0, f64::from(lpa::NANOS_PER_SEC - 1)) as u32;
    (secs as u64, nanos)
}

/// `GraphwarLongPressAnimation`：转一圈就停的 `draw_arc` 动画（`Control` 子类）。
#[derive(GodotClass)]
#[class(base = Control)]
pub struct GraphwarLongPressAnimation {
    base: Base<Control>,

    /// 活体状态对应原版 Option<Instant>，None 的纳秒槽是 1e9。
    started: Option<Instant>,

    /// 仅用于脚本手动推进，按钮启动时清空。
    probe_elapsed: Option<f64>,
    elapsed: f64,
    last_center: Vector2,

    /// 最近一次算出来的角度（`elapsed × 4π`）。观测点。
    last_angle: f64,

    /// `_draw` 被引擎调用过几次。
    draw_calls: i64,
    /// 累计发出过几条 `draw_arc`（每次绘制恒 2 条）。
    arc_total: i64,
    /// 动画**自己**结束过几次（`angle > 2π` 那条分支）。
    finished_count: i64,
}

#[godot_api]
impl IControl for GraphwarLongPressAnimation {
    fn init(base: Base<Control>) -> Self {
        Self {
            base,
            started: None,
            probe_elapsed: None,
            last_center: Vector2::ZERO,
            elapsed: 0.0,
            last_angle: 0.0,
            draw_calls: 0,
            arc_total: 0,
            finished_count: 0,
        }
    }

    /// `_draw`：原版 `GraphwarLongPressAnimation::draw`（vaddr `0x4d8100`，1232 B）。
    ///
    /// 顺序与指令一致：先判 `is_running`（`0x4d8110`，`nanos == 1e9` 直接返回），
    /// 再算 elapsed/angle 画**两条弧**（`0x4d8485` 黑、`0x4d84ed` 白），
    /// 最后判 `angle > 2π` 并写哨兵（`0x4d8503` / `0x4d850d`）。
    fn draw(&mut self) {
        self.draw_calls += 1;

        let Some(started) = self.started else { return };
        let pos = self.base().get_parent().unwrap().cast::<Control>().get_position();
        let size = self.base().get_parent().unwrap().cast::<Control>().get_size();
        let window_width = DisplayServer::singleton().window_get_size().x;
        let global_x = self.base().get_global_position().x;
        let geometry = lpa::geometry((pos.x, pos.y), (size.x, size.y), window_width, global_x);
        self.last_center = Vector2::new(geometry.v8, geometry.y);

        let (secs, nanos) = if let Some(probe) = self.probe_elapsed {
            split_secs(probe)
        } else {
            let elapsed = started.elapsed();
            (elapsed.as_secs(), elapsed.subsec_nanos())
        };
        self.elapsed = lpa::elapsed_secs(SpinState::started(0, 0), secs, nanos);
        self.last_angle = lpa::spin_angle(self.elapsed);
        let frame = lpa::draw_frame(SpinState::started(0, 0), secs, nanos, geometry);
        let finished = matches!(frame, Frame::Finished(_));

        match frame {
            // `0x4d8115`：没在动画 ⇒ 一个图元都不发。
            Frame::Idle => {}
            Frame::Drawing(plan) | Frame::Finished(plan) => {
                for call in &plan {
                    let (center, radius, start, end, points, color, width, antialiased) =
                        arc_args(call);
                    // `base_mut()` 握着 `&mut self` ⇒ 计数只能在作用域外累加（文件头第 1 条）。
                    self.base_mut()
                        .draw_arc_ex(
                            Vector2::new(center.0, center.1),
                            radius,
                            start,
                            end,
                            points,
                            color_of(color),
                        )
                        .width(width)
                        .antialiased(antialiased)
                        .done();
                }
                self.arc_total += plan.len() as i64;
            }
        }

        if finished {
            // `0x4d850d`：只写 nanos = 1e9（secs 原样保留）。
            self.started = None;
            self.finished_count += 1;
        }
    }
}

#[godot_api]
impl GraphwarLongPressAnimation {
    /// 脚本验收入口，按钮直接传第二个 Instant。
    #[func]
    fn press(&mut self) {
        self.begin_press(Instant::now());
        self.base_mut().queue_redraw();
    }

    pub(crate) fn begin_press(&mut self, started: Instant) {
        self.started = Some(started);
        self.probe_elapsed = None;
        self.elapsed = 0.0;
        self.last_angle = 0.0;
    }

    /// 显式设置过模拟时间后，直至再次按下都只采样该时间。活体按钮不调用。
    #[func]
    fn advance(&mut self, delta: f64) {
        if self.started.is_some() {
            self.elapsed += delta.max(0.0);
            self.probe_elapsed = Some(self.elapsed);
            self.last_angle = lpa::spin_angle(self.elapsed);
            self.base_mut().queue_redraw();
        }
    }

    #[func]
    pub(crate) fn release(&mut self) {
        self.started = None;
    }

    #[func]
    fn is_running(&self) -> bool {
        self.started.is_some()
    }

    #[func]
    fn elapsed(&self) -> f64 {
        self.elapsed
    }

    /// 最近一次算出来的角度（弧度）；未启动时是 `0.0`。
    #[func]
    fn angle(&self) -> f64 {
        self.last_angle
    }

    /// 动画时长（秒）= `SPIN_LIMIT / SPIN_RATE` = `2π / 4π` = `0.5`。
    #[func]
    fn spin_duration_secs(&self) -> f64 {
        lpa::SPIN_DURATION_SECS
    }

    /// `_draw` 被引擎调用过几次。
    #[func]
    fn draw_call_count(&self) -> i64 {
        self.draw_calls
    }

    /// 场景验收读回最近一次送给 draw_arc 的中心。
    #[func]
    fn last_center(&self) -> Vector2 {
        self.last_center
    }

    /// 累计发出过几条 `draw_arc`。
    #[func]
    fn arc_total(&self) -> i64 {
        self.arc_total
    }

    /// 动画**自己**结束过几次（`angle > 2π` 那条分支）。
    #[func]
    fn finished_count(&self) -> i64 {
        self.finished_count
    }
}

// ---------------------------------------------------------------------------
// 单测（**不碰引擎**：只钉住「本类用的是哪份常量/算式」）
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// T80. gdext 登记存储 / 注册驱动 / `__init::__inner_init`（本轮落码的 6 条宏产物）
// ---------------------------------------------------------------------------
//
// 这 6 条是 `GraphwarLongPressAnimation` 的**宏产物**：源码层对应物是 `#[derive(GodotClass)]` /
// `#[godot_api]` 属性，不是手写 fn（`tools/function_coverage.py` 的 R3 判法）。本仓把每条
// **机器函数**落成一个 fn：文档给该机器函数的 FDE / `panic::Location` / `.data` 静态槽 /
// 重定位槽 / 调用链，函数体复述它的**可观测动作**（遍历登记表 / 依次调用胶水）。
// 台账：`fixtures/f3_rest_anchors.tsv`；审计：`docs/06-verification.md` (6-122)。
//
// ## `__registration_storage::STORAGE`（arm64 每类一份 56 B）
//
// arm64 `.symtab`：`GraphwarLongPressAnimation::__registration_storage::STORAGE` @ arm64 `0x8b4330`
// （56 B；`tools/arm64_sym.py find __registration_storage` 共 12 份，每类一份）。
// x86 侧同构的 `.data` 静态块（**观测**：每条地址都是本节某条指令的 rip 目标）：
//
// | 偏移 | x86 地址 | 读者 | 语义 |
// |---|---|---|---|
// | +0x00 | `0x9c0eb8` | 两条注册驱动的 `lock cmpxchg` / `xchg` | 状态字（原子） |
// | +0x04 | `0x9c0ebc` | `movzx` 读 / `mov byte,1` 写 | poison 字节 |
// | +0x10 | `0x9c0ec8` | `__register_methods` | 表 A 指针 |
// | +0x18 | `0x9c0ed0` | `__register_methods` | 表 A 长度 |
// | +0x20 | `0x9c0ed8` | 读全 8 槽那条 `__init::__inner_init` | 未定 |
// | +0x28 | `0x9c0ee0` | `__register_constants` | 表 B 指针 |
// | +0x30 | `0x9c0ee8` | `__register_constants` | 表 B 长度 |
//
// ⚠️ `.data` 初值（直接读 ELF）：`[0x9c0ec8]` = **8**、`[0x9c0ed0]` = **0**、
// `[0x9c0ee0]` = **8**、`[0x9c0ee8]` = **0** ⇒ 指针初值不是合法指针、长度初值为 0 ⇒ **静态初值下循环不执行**；表在运行期被填充（填充者未知）。
// 表的**填充者未知**（`UNKNOWNS` 里有这一条；缺运行时观测）。
//
// ## 两条注册驱动的名字 = **推断**；体 = 观测
//
// 它们被**同一个 3 指令 thunk** 依次取用：`0x40e660`: `push rax` /
// `call *0x9bb610` / `pop rax` / `jmp *0x9bb618` ⇒ A 先于 B。
// arm64 `.symtab` 每类恰好两条 `ImplementsGodotApi::__register_methods` /
// `::__register_constants`（各 400 B，methods 地址更低）；Windows 2.0.60 COFF 同名两条
// （`fixtures/windows_name_to_addr.tsv`，`无一对一锚`）。⇒ A = `__register_methods`、
// B = `__register_constants`。**顺序是观测，名字本身仍是推断**（缺 gdext 版本的 trait 声明序）。

/// 表 A 的两个 `.data` 槽：`(指针, 长度)` —— `__register_methods` 读它们。
pub const REGISTER_METHODS_TABLE_SLOTS: (u64, u64) = (0x9c0ec8, 0x9c0ed0);
/// 表 B 的两个 `.data` 槽：`(指针, 长度)` —— `__register_constants` 读它们。
pub const REGISTER_CONSTANTS_TABLE_SLOTS: (u64, u64) = (0x9c0ee0, 0x9c0ee8);
/// 依次取用这两条注册驱动的 thunk：`push rax` / `call *A` / `pop rax` / `jmp *B`。
pub const REGISTER_THUNK: u64 = 0x40e660;
/// 两条注册驱动在重定位表里的槽（A = methods，B = constants）。
pub const REGISTER_SLOTS: (u64, u64) = (0x9bb610, 0x9bb618);

/// 一条 gdext 胶水 / 引擎调用（原版 `call` 指令）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct GlueCall {
    /// 调用点（vaddr）。
    pub site: u64,
    /// 被调者（vaddr）；间接调用时是重定位槽的 addend。
    pub target: u64,
    /// 间接调用经过的重定位槽（直接 `call rel32` 时为 0）。
    pub slot: u64,
}

/// gdext 胶水的宿主：原版每条 `call` 直接落到引擎 / gdext；本仓把它抽象成一个动作。
pub trait GlueHost {
    /// 执行一条调用。
    fn call(&mut self, c: GlueCall);
}

/// 按地址顺序把该机器函数 FDE 内**全部** `call` 指令交给宿主，返回条数。
///
/// ⚠️ 清单是**普查**（census）：panic 冷臂、drop、全局构造的调用**都在里面**。
/// 「哪几条属于直线路径」本轮没做控制流分析 ⇒ 清单**不是**执行序列（档位：清单=观测，
/// 直线划分=未知）。
pub fn replay_calls(calls: &[GlueCall], host: &mut dyn GlueHost) -> usize {
    for c in calls {
        host.call(*c);
    }
    calls.len()
}

/// 遍历一张「登记项表」并逐项调用，返回条数。
///
/// 原版的表是 `(ptr,len)` 两个静态槽（见本节 `STORAGE` 表）；这里把它作为参数表达 ——
/// 本仓没有「gdext 全局登记存储」这一层（宏产物，见 `AGENTS.md` §4）。
pub fn run_register_table(table: &[fn()]) -> usize {
    for f in table {
        f();
    }
    table.len()
}

/// `0x4d7bc0` —— `GraphwarLongPressAnimation::__register_methods`（**名字推断**，**体观测**）
///
/// FDE `0x4d7bc0..0x4d7d39`（`0x179` = 377 B）；`panic::Location` = `src/graphwar_long_press_animation.rs:17:1`。
/// 重定位槽 `0x9bb610`（同一 thunk 的 A 半）。
///
/// ```text
/// 0x4d7bd4  lock cmpxchg dword ptr [rip + 0x4e92dc], ecx  @0x9c0eb8 (<bin 0000000000000000>)
/// 0x4d7bfa  movzx   eax, byte ptr [rip + 0x4e92bb]   @0x9c0ebc (<bin 0000000000000000>)
/// 0x4d7c09  mov     r15, qword ptr [rip + 0x4e92c0]  @0x9c0ed0 (<bin 0000000000000000>)
/// 0x4d7c15  mov     r12, qword ptr [rip + 0x4e92ac]  @0x9c0ec8 (<bin 0800000000000000>)
/// 0x4d7c30  call    qword ptr [r12 + r13]
/// 0x4d7c41  movabs  rax, 0x7fffffffffffffff          imm=0x7fffffffffffffff
/// 0x4d7c59  xchg    dword ptr [rip + 0x4e9259], eax  @0x9c0eb8 (<bin 0000000000000000>)
/// 0x4d7cfa  mov     byte ptr [rip + 0x4e91bb], 1     @0x9c0ebc (<bin 0000000000000000>)
/// ```
///
/// 状态机（逐条在上面）：抢状态字 → poison 字节检查 → **遍历表 A**（`call *(%r12,%r13)`，步长 8）
/// → `xchg` 释放（老值 == 2 走唤醒）→ poison 时置字节 1；poison 后再进入走
/// `Result::unwrap()` 的 Err 臂（panic 面 `0x1c3b13`）。
///
/// 落码：只落「逐项遍历登记表」这一步（状态机 / 唤醒 / poison panic 在本仓没有对应层，
/// 见本节文档与 `UNKNOWNS`）。档位：**观测**（体）+ **推断**（名）。
pub fn register_methods(table: &[fn()]) -> usize {
    // 0x4d7bc0 本函数起点；FDE 0x4d7bc0..0x4d7d39（377 B）
    // 0x4d7c30  call qword ptr [r12 + r13]   ← 本行模型：逐项调用表 A
    run_register_table(table)
}

/// `0x4d7d40` —— `GraphwarLongPressAnimation::__register_constants`（**名字推断**，**体观测**）
///
/// 与 [`register_methods`] **逐指令同形**，唯一差别 = 读的是**表 B**
/// （`0x9c0ee0` 指针 / `0x9c0ee8` 长度）。FDE `0x4d7d40..0x4d7eb9`
/// （`0x179` = 377 B）；`panic::Location` = `src/graphwar_long_press_animation.rs:17:1`；重定位槽 `0x9bb618`。
/// 档位：**观测**（体）+ **推断**（名）。
pub fn register_constants(table: &[fn()]) -> usize {
    // 0x4d7d40 本函数起点；FDE 0x4d7d40..0x4d7eb9（377 B）
    // 与 register_methods 同形：表 B 的指针/长度 = 0x9c0ee0 / 0x9c0ee8
    run_register_table(table)
}

/// `0x4bd650` —— `GraphwarLongPressAnimation` 的 `_::__init::__inner_init`（Location `17:1`）
///
/// FDE `0x4bd650..0x4bd7f6`（`0x1a6` = 422 B）；重定位槽 `0x9ba2a0`
/// （该类 4 个 `__init::__inner_init` 落在连续 4 槽里，见本节文档头）。
/// 名字 / 归属：**推断**（4 槽连续 + arm64 每类 4 个同名符号；缺 gdext vtable 槽序对齐）。
///
/// 调用链（顺序 = 指令顺序，逐条见 [`INNER_INIT_L17A_CALLS`]）：
/// * `0x4bd6bd` `call 0x460bb0`（槽 0x9baaf0）
/// * `0x4bd734` `call 0x8f5cc0`（槽 0x9ba9c8）
/// * `0x4bd73f` `call 0x907300`（槽 0x9ba9d0）
/// * `0x4bd77c` `call 0x925430`（槽 0x9ba678）
/// * `0x4bd78b` `call 0x4ff9bd`
/// * `0x4bd79c` `call 0x8f5db0`（槽 0x9ba9d8）
/// * `0x4bd7a7` `call 0x907300`（槽 0x9ba9d0）
/// * `0x4bd7bf` `call 0x925623`（槽 0x9ba668）
/// * `0x4bd7c5` `call 0x925623`（槽 0x9ba668）
/// * `0x4bd7d5` `call 0x4da1e0`
/// * `0x4bd7dc` `call 0x9254ab`（槽 0x9ba5b8）
/// * `0x4bd7e5` `call 0x4da440`
/// * `0x4bd7ea` `call 0x925623`（槽 0x9ba668）
/// * `0x4bd7f0` `call 0x9254ab`（槽 0x9ba5b8）
///
/// 档位：**观测**（体：FDE + 槽 + 每条 `call`）。
pub fn inner_init_l17a(host: &mut dyn GlueHost) -> usize {
    // 0x4bd650 本函数起点；FDE 0x4bd650..0x4bd7f6（422 B）
    replay_calls(INNER_INIT_L17A_CALLS, host)
}

pub const INNER_INIT_L17A_CALLS: &[GlueCall] = &[
    // 0x4bd6bd: call 0x460bb0（经槽 0x9baaf0）
    GlueCall { site: 0x4bd6bd, target: 0x460bb0, slot: 0x9baaf0 },
    // 0x4bd734: call 0x8f5cc0（经槽 0x9ba9c8）
    GlueCall { site: 0x4bd734, target: 0x8f5cc0, slot: 0x9ba9c8 },
    // 0x4bd73f: call 0x907300（经槽 0x9ba9d0）
    GlueCall { site: 0x4bd73f, target: 0x907300, slot: 0x9ba9d0 },
    // 0x4bd77c: call 0x925430（经槽 0x9ba678）
    GlueCall { site: 0x4bd77c, target: 0x925430, slot: 0x9ba678 },
    // 0x4bd78b: call 0x4ff9bd（直接）
    GlueCall { site: 0x4bd78b, target: 0x4ff9bd, slot: 0x0 },
    // 0x4bd79c: call 0x8f5db0（经槽 0x9ba9d8）
    GlueCall { site: 0x4bd79c, target: 0x8f5db0, slot: 0x9ba9d8 },
    // 0x4bd7a7: call 0x907300（经槽 0x9ba9d0）
    GlueCall { site: 0x4bd7a7, target: 0x907300, slot: 0x9ba9d0 },
    // 0x4bd7bf: call 0x925623（经槽 0x9ba668）
    GlueCall { site: 0x4bd7bf, target: 0x925623, slot: 0x9ba668 },
    // 0x4bd7c5: call 0x925623（经槽 0x9ba668）
    GlueCall { site: 0x4bd7c5, target: 0x925623, slot: 0x9ba668 },
    // 0x4bd7d5: call 0x4da1e0（直接）
    GlueCall { site: 0x4bd7d5, target: 0x4da1e0, slot: 0x0 },
    // 0x4bd7dc: call 0x9254ab（经槽 0x9ba5b8）
    GlueCall { site: 0x4bd7dc, target: 0x9254ab, slot: 0x9ba5b8 },
    // 0x4bd7e5: call 0x4da440（直接）
    GlueCall { site: 0x4bd7e5, target: 0x4da440, slot: 0x0 },
    // 0x4bd7ea: call 0x925623（经槽 0x9ba668）
    GlueCall { site: 0x4bd7ea, target: 0x925623, slot: 0x9ba668 },
    // 0x4bd7f0: call 0x9254ab（经槽 0x9ba5b8）
    GlueCall { site: 0x4bd7f0, target: 0x9254ab, slot: 0x9ba5b8 },
];

/// `0x4bd800` —— `GraphwarLongPressAnimation` 的 `_::__init::__inner_init`（Location `31:1`）
///
/// FDE `0x4bd800..0x4bda4f`（`0x24f` = 591 B）；重定位槽 `0x9ba298`
/// （该类 4 个 `__init::__inner_init` 落在连续 4 槽里，见本节文档头）。
/// 名字 / Location：**观测**（`fixtures/windows_name_to_addr.tsv` 的 `唯一锚`）。
///
/// 调用链（顺序 = 指令顺序，逐条见 [`INNER_INIT_L31_CALLS`]）：
/// * `0x4bd8cc` `call 0x460bb0`（槽 0x9baaf0）
/// * `0x4bd98d` `call 0x8f5cc0`（槽 0x9ba9c8）
/// * `0x4bd998` `call 0x907300`（槽 0x9ba9d0）
/// * `0x4bd9d5` `call 0x925430`（槽 0x9ba678）
/// * `0x4bd9e4` `call 0x4ff9bd`
/// * `0x4bd9f5` `call 0x8f5db0`（槽 0x9ba9d8）
/// * `0x4bda00` `call 0x907300`（槽 0x9ba9d0）
/// * `0x4bda18` `call 0x925623`（槽 0x9ba668）
/// * `0x4bda1e` `call 0x925623`（槽 0x9ba668）
/// * `0x4bda2e` `call 0x4da1e0`
/// * `0x4bda35` `call 0x9254ab`（槽 0x9ba5b8）
/// * `0x4bda3e` `call 0x4da440`
/// * `0x4bda43` `call 0x925623`（槽 0x9ba668）
/// * `0x4bda49` `call 0x9254ab`（槽 0x9ba5b8）
///
/// 档位：**观测**（体：FDE + 槽 + 每条 `call`）。
pub fn inner_init_l31(host: &mut dyn GlueHost) -> usize {
    // 0x4bd800 本函数起点；FDE 0x4bd800..0x4bda4f（591 B）
    replay_calls(INNER_INIT_L31_CALLS, host)
}

pub const INNER_INIT_L31_CALLS: &[GlueCall] = &[
    // 0x4bd8cc: call 0x460bb0（经槽 0x9baaf0）
    GlueCall { site: 0x4bd8cc, target: 0x460bb0, slot: 0x9baaf0 },
    // 0x4bd98d: call 0x8f5cc0（经槽 0x9ba9c8）
    GlueCall { site: 0x4bd98d, target: 0x8f5cc0, slot: 0x9ba9c8 },
    // 0x4bd998: call 0x907300（经槽 0x9ba9d0）
    GlueCall { site: 0x4bd998, target: 0x907300, slot: 0x9ba9d0 },
    // 0x4bd9d5: call 0x925430（经槽 0x9ba678）
    GlueCall { site: 0x4bd9d5, target: 0x925430, slot: 0x9ba678 },
    // 0x4bd9e4: call 0x4ff9bd（直接）
    GlueCall { site: 0x4bd9e4, target: 0x4ff9bd, slot: 0x0 },
    // 0x4bd9f5: call 0x8f5db0（经槽 0x9ba9d8）
    GlueCall { site: 0x4bd9f5, target: 0x8f5db0, slot: 0x9ba9d8 },
    // 0x4bda00: call 0x907300（经槽 0x9ba9d0）
    GlueCall { site: 0x4bda00, target: 0x907300, slot: 0x9ba9d0 },
    // 0x4bda18: call 0x925623（经槽 0x9ba668）
    GlueCall { site: 0x4bda18, target: 0x925623, slot: 0x9ba668 },
    // 0x4bda1e: call 0x925623（经槽 0x9ba668）
    GlueCall { site: 0x4bda1e, target: 0x925623, slot: 0x9ba668 },
    // 0x4bda2e: call 0x4da1e0（直接）
    GlueCall { site: 0x4bda2e, target: 0x4da1e0, slot: 0x0 },
    // 0x4bda35: call 0x9254ab（经槽 0x9ba5b8）
    GlueCall { site: 0x4bda35, target: 0x9254ab, slot: 0x9ba5b8 },
    // 0x4bda3e: call 0x4da440（直接）
    GlueCall { site: 0x4bda3e, target: 0x4da440, slot: 0x0 },
    // 0x4bda43: call 0x925623（经槽 0x9ba668）
    GlueCall { site: 0x4bda43, target: 0x925623, slot: 0x9ba668 },
    // 0x4bda49: call 0x9254ab（经槽 0x9ba5b8）
    GlueCall { site: 0x4bda49, target: 0x9254ab, slot: 0x9ba5b8 },
];

/// `0x4bda50` —— `GraphwarLongPressAnimation` 的 `_::__init::__inner_init`（Location `17:1`）
///
/// FDE `0x4bda50..0x4bdbfa`（`0x1aa` = 426 B）；重定位槽 `0x9ba2b0`
/// （该类 4 个 `__init::__inner_init` 落在连续 4 槽里，见本节文档头）。
/// 名字 / 归属：**推断**（4 槽连续 + arm64 每类 4 个同名符号；缺 gdext vtable 槽序对齐）。
///
/// 调用链（顺序 = 指令顺序，逐条见 [`INNER_INIT_L17B_CALLS`]）：
/// * `0x4bdaae` `call 0x8c5120`（槽 0x9baaf8）
/// * `0x4bdae7` `call 0x8c5120`（槽 0x9baaf8）
/// * `0x4bdb3c` `call 0x8f5cc0`（槽 0x9ba9c8）
/// * `0x4bdb47` `call 0x907300`（槽 0x9ba9d0）
/// * `0x4bdb90` `call 0x925430`（槽 0x9ba678）
/// * `0x4bdb9f` `call 0x8f5db0`（槽 0x9ba9d8）
/// * `0x4bdba7` `call 0x907300`（槽 0x9ba9d0）
/// * `0x4bdbc1` `call 0x925623`（槽 0x9ba668）
/// * `0x4bdbc7` `call 0x925623`（槽 0x9ba668）
/// * `0x4bdbd7` `call 0x4da330`
/// * `0x4bdbde` `call 0x9254ab`（槽 0x9ba5b8）
/// * `0x4bdbe9` `call 0x4da440`
/// * `0x4bdbee` `call 0x925623`（槽 0x9ba668）
/// * `0x4bdbf4` `call 0x9254ab`（槽 0x9ba5b8）
///
/// 档位：**观测**（体：FDE + 槽 + 每条 `call`）。
pub fn inner_init_l17b(host: &mut dyn GlueHost) -> usize {
    // 0x4bda50 本函数起点；FDE 0x4bda50..0x4bdbfa（426 B）
    replay_calls(INNER_INIT_L17B_CALLS, host)
}

pub const INNER_INIT_L17B_CALLS: &[GlueCall] = &[
    // 0x4bdaae: call 0x8c5120（经槽 0x9baaf8）
    GlueCall { site: 0x4bdaae, target: 0x8c5120, slot: 0x9baaf8 },
    // 0x4bdae7: call 0x8c5120（经槽 0x9baaf8）
    GlueCall { site: 0x4bdae7, target: 0x8c5120, slot: 0x9baaf8 },
    // 0x4bdb3c: call 0x8f5cc0（经槽 0x9ba9c8）
    GlueCall { site: 0x4bdb3c, target: 0x8f5cc0, slot: 0x9ba9c8 },
    // 0x4bdb47: call 0x907300（经槽 0x9ba9d0）
    GlueCall { site: 0x4bdb47, target: 0x907300, slot: 0x9ba9d0 },
    // 0x4bdb90: call 0x925430（经槽 0x9ba678）
    GlueCall { site: 0x4bdb90, target: 0x925430, slot: 0x9ba678 },
    // 0x4bdb9f: call 0x8f5db0（经槽 0x9ba9d8）
    GlueCall { site: 0x4bdb9f, target: 0x8f5db0, slot: 0x9ba9d8 },
    // 0x4bdba7: call 0x907300（经槽 0x9ba9d0）
    GlueCall { site: 0x4bdba7, target: 0x907300, slot: 0x9ba9d0 },
    // 0x4bdbc1: call 0x925623（经槽 0x9ba668）
    GlueCall { site: 0x4bdbc1, target: 0x925623, slot: 0x9ba668 },
    // 0x4bdbc7: call 0x925623（经槽 0x9ba668）
    GlueCall { site: 0x4bdbc7, target: 0x925623, slot: 0x9ba668 },
    // 0x4bdbd7: call 0x4da330（直接）
    GlueCall { site: 0x4bdbd7, target: 0x4da330, slot: 0x0 },
    // 0x4bdbde: call 0x9254ab（经槽 0x9ba5b8）
    GlueCall { site: 0x4bdbde, target: 0x9254ab, slot: 0x9ba5b8 },
    // 0x4bdbe9: call 0x4da440（直接）
    GlueCall { site: 0x4bdbe9, target: 0x4da440, slot: 0x0 },
    // 0x4bdbee: call 0x925623（经槽 0x9ba668）
    GlueCall { site: 0x4bdbee, target: 0x925623, slot: 0x9ba668 },
    // 0x4bdbf4: call 0x9254ab（经槽 0x9ba5b8）
    GlueCall { site: 0x4bdbf4, target: 0x9254ab, slot: 0x9ba5b8 },
];



#[cfg(test)]
mod tests {
    use super::*;

    // ---- T80：gdext 宏产物落码的自校验（期望值全部来自反汇编）-----------------

    /// 记录宿主：把收到的调用按顺序存下来。
    struct Recorder(Vec<GlueCall>);
    impl GlueHost for Recorder {
        fn call(&mut self, c: GlueCall) {
            self.0.push(c);
        }
    }

    /// `__register_methods` / `__register_constants` 同形：只落「遍历登记表」。
    #[test]
    fn register_tables_are_run_entry_by_entry() {
        use std::sync::atomic::{AtomicUsize, Ordering};
        static HITS: AtomicUsize = AtomicUsize::new(0);
        fn t1() {
            HITS.fetch_add(1, Ordering::SeqCst);
        }
        fn t2() {
            HITS.fetch_add(10, Ordering::SeqCst);
        }
        let table: [fn(); 2] = [t1, t2];
        assert_eq!(run_register_table(&table), 2);
        assert_eq!(HITS.load(Ordering::SeqCst), 11);
        assert_eq!(run_register_table(&[]), 0);
    }

    /// 表槽 / thunk / 重定位槽：每个数都是本节某条指令的 rip 目标。
    #[test]
    fn storage_slots_and_thunk_are_the_disassembly_constants() {
        assert_eq!(REGISTER_THUNK & 0xf, 0, "thunk 表 16 字节对齐");
        assert_eq!(REGISTER_SLOTS.1 - REGISTER_SLOTS.0, 8, "A/B 两个槽相邻");
        assert_eq!(REGISTER_METHODS_TABLE_SLOTS.1 - REGISTER_METHODS_TABLE_SLOTS.0, 8);
        assert_eq!(REGISTER_CONSTANTS_TABLE_SLOTS.1 - REGISTER_CONSTANTS_TABLE_SLOTS.0, 8);
    }

    /// 每条 `__init::__inner_init` 的调用**普查**条数（从各自指令流数出来的）。
    #[test]
    fn inner_init_call_census_matches_the_disassembly() {
        assert_eq!(INNER_INIT_L17A_CALLS.len(), 14, "l17a 的 call 普查条数");
        assert_eq!(INNER_INIT_L31_CALLS.len(), 14, "l31 的 call 普查条数");
        assert_eq!(INNER_INIT_L17B_CALLS.len(), 14, "l17b 的 call 普查条数");
    }

    /// 普查里的每条调用点必须落在**该函数自己的 FDE** 内。
    #[test]
    fn inner_init_call_sites_lie_inside_their_own_fde() {
        for c in INNER_INIT_L17A_CALLS {
            assert!((0x4bd650..0x4bd7f6).contains(&c.site), "l17a: {:#x} 不在 FDE", c.site);
        }
        for c in INNER_INIT_L31_CALLS {
            assert!((0x4bd800..0x4bda4f).contains(&c.site), "l31: {:#x} 不在 FDE", c.site);
        }
        for c in INNER_INIT_L17B_CALLS {
            assert!((0x4bda50..0x4bdbfa).contains(&c.site), "l17b: {:#x} 不在 FDE", c.site);
        }
    }

    /// 时长 = `2π / 4π` = 0.5 s，与 500 ms 长按阈值**数值相同**（推断：同一个常量）。
    #[test]
    fn spin_duration_is_half_a_second() {
        assert!((lpa::SPIN_DURATION_SECS - 0.5).abs() < 1e-12);
        assert!((lpa::SPIN_LIMIT / lpa::SPIN_RATE - 0.5).abs() < 1e-12);
        assert!((lpa::SPIN_LIMIT - std::f64::consts::TAU).abs() < 1e-12);
    }

    /// 哨兵是 `nanos = 1e9`：`STOPPED` 不跑，`started` 跑，`stopped()` 只改 nanos。
    #[test]
    fn sentinel_nanos_marks_the_stopped_state() {
        assert!(!SpinState::STOPPED.is_running());
        let s = SpinState::started(7, 123);
        assert!(s.is_running());
        let off = s.stopped();
        assert!(!off.is_running());
        assert_eq!(off.secs, 7, "stopped() 只写 nanos");
        assert_eq!(off.nanos, lpa::SENTINEL_NANOS);
    }

    /// `_draw` 的两条弧：黑 `(-0.2 → angle+0.2)`、白 `(0 → angle)`，点数 30、不抗锯齿。
    ///
    /// 这是验收脚本里「arc_total == 2」那条断言在 Rust 侧的对应物。
    #[test]
    fn draw_plan_is_two_arcs_with_the_documented_arguments() {
        let g = lpa::geometry((10.0, 20.0), (60.0, 90.0), 0, 0.0);
        let plan = lpa::draw_plan(g, 1.5);
        assert_eq!(plan.len(), 2);
        for call in &plan {
            assert_eq!(call.esi, 0x1e, "点数是 0x1e = 30（观测）");
            assert_eq!(call.ecx, 0, "antialiased = 0（观测）");
            // xmm0/xmm1 = center、xmm2 = radius —— 两次绘制共用。
            assert_eq!(call.xmm0, g.v8);
            assert_eq!(call.xmm1, g.y);
            assert_eq!(call.xmm2, g.v10);
        }
        // 黑：角度两端各外扩 0.2，线宽按 0.2 那圈加粗。
        assert!((plan[0].xmm3 - (-0.2)).abs() < 1e-6);
        assert!((plan[0].xmm4 - 1.7).abs() < 1e-5);
        assert_eq!(plan[0].color, FxColor::BLACK);
        // 白：从 0 扫到 angle，线宽是 v4c。
        assert_eq!(plan[1].xmm3, 0.0);
        assert!((plan[1].xmm4 - 1.5).abs() < 1e-6);
        assert!((plan[1].xmm5 - g.v4c).abs() < 1e-6);
        assert_eq!(plan[1].color, FxColor::WHITE);
    }

    /// `arc_args` 是**纯搬运**：`DrawCall` 的 8 个槽一个不丢、一个不错位。
    #[test]
    fn arc_args_maps_every_slot_without_reordering() {
        let call = DrawCall {
            xmm0: 1.0,
            xmm1: 2.0,
            xmm2: 3.0,
            xmm3: 4.0,
            xmm4: 5.0,
            xmm5: 6.0,
            color: FxColor::WHITE,
            esi: 0x1e,
            ecx: 1,
        };
        let (center, radius, start, end, points, color, width, aa) = arc_args(&call);
        assert_eq!(center, (1.0, 2.0));
        assert_eq!(radius, 3.0);
        assert_eq!(start, 4.0);
        assert_eq!(end, 5.0);
        assert_eq!(points, 30);
        assert_eq!(color, FxColor::WHITE);
        assert_eq!(width, 6.0);
        assert!(aa, "ecx != 0 ⇒ antialiased");
    }

    /// `split_secs` 把累加的 f64 拆成 `(secs, nanos)`，且与 `elapsed_secs` 往返一致。
    #[test]
    fn split_secs_round_trips_through_elapsed_secs() {
        for e in [0.0_f64, 0.25, 0.5, 1.0, 1.75] {
            let (secs, nanos) = split_secs(e);
            let back = lpa::elapsed_secs(SpinState::started(0, 0), secs, nanos);
            assert!((back - e).abs() < 1e-6, "e={e} back={back}");
        }
        assert_eq!(split_secs(-1.0), (0, 0), "负值夹到 0");
        // 1e9 ns 是哨兵值，绝不能出现在"正在跑"的状态里。
        let (_, nanos) = split_secs(0.999_999_999_9);
        assert!(nanos < lpa::NANOS_PER_SEC, "nanos={nanos} 不得等于哨兵");
    }

    /// 0.5 s 正好越过终点：`angle = 0.5 × 4π = 2π`，而判据是**严格大于**。
    #[test]
    fn finish_threshold_is_strictly_greater_than_two_pi() {
        assert!(!lpa::is_finished(lpa::spin_angle(lpa::SPIN_DURATION_SECS)));
        assert!(lpa::is_finished(lpa::spin_angle(lpa::SPIN_DURATION_SECS + 1e-6)));
        let g = lpa::geometry((0.0, 0.0), (10.0, 30.0), 0, 0.0);
        assert!(matches!(
            lpa::draw_frame(SpinState::STOPPED, 0, 0, g),
            Frame::Idle
        ));
        assert!(matches!(
            lpa::draw_frame(SpinState::started(0, 0), 1, 0, g),
            Frame::Finished(_)
        ));
        assert!(matches!(
            lpa::draw_frame(SpinState::started(0, 0), 0, 0, g),
            Frame::Drawing(_)
        ));
    }
}
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;
