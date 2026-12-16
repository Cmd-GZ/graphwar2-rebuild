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
        name: "样板：Struct",
        vaddr: 0x4bd430,
        size: 544,
        anchors: &[(10, 10)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
    },
    OrigFn {
        name: "样板：InherentImpl",
        vaddr: 0x4bd650,
        size: 432,
        anchors: &[(17, 1)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
    },
    OrigFn {
        name: "样板：ITraitImpl",
        vaddr: 0x4bd800,
        size: 592,
        anchors: &[(31, 1)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
    },
    OrigFn {
        name: "样板：写入方法、常量两张回调表",
        vaddr: 0x4bda50,
        size: 432,
        anchors: &[(17, 1)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
    },
    OrigFn {
        name: "样板：__register_methods",
        vaddr: 0x4d7bc0,
        size: 384,
        anchors: &[(17, 1)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
    },
    OrigFn {
        name: "样板：__register_constants",
        vaddr: 0x4d7d40,
        size: 384,
        anchors: &[(17, 1)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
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
#[cfg(any(test, not(feature = "player-build")))]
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

/// Linux 0x4d810d 读 +0x20，0x4d811e 取 +0x18。静态类型按 Option<Instant> 推断。
#[repr(C)]
#[derive(GodotClass)]
#[class(base = Control)]
pub struct GraphwarLongPressAnimation {
    base: Base<Control>,
    started: Option<Instant>,
    #[cfg(not(feature = "player-build"))]
    diagnostics: AnimationDiagnostics,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use std::mem::{offset_of, size_of};
    type A = GraphwarLongPressAnimation;
    let extra = size_of::<Gd<Control>>() - 16;
    assert!(offset_of!(A, base) == 0);
    assert!(offset_of!(A, started) == 0x18 + extra);
    if !cfg!(debug_assertions) { assert!(extra == 0); }
    if cfg!(feature = "player-build") {
        assert!(size_of::<A>() == 0x28 + extra);
    }
};

#[godot_api]
impl IControl for GraphwarLongPressAnimation {
    fn init(base: Base<Control>) -> Self {
        Self {
            base,
            started: None,
            #[cfg(not(feature = "player-build"))]
            diagnostics: AnimationDiagnostics::default(),
        }
    }

    /// Linux 0x42db05..0x42db0a，Windows RVA 0x44a6f..0x44a74。
    fn ready(&mut self) {
        self.base_mut().set_z_index(10);
    }

    /// Linux 0x430c4a..0x430c79，Windows RVA 0x44ab5..0x44ae8。
    /// 时间和停止条件由 draw 读取，process 只检查启动时刻是否存在。
    fn process(&mut self, _delta: f64) {
        if self.started.is_some() {
            self.base_mut().queue_redraw();
        }
    }

    /// `_draw`：原版 `GraphwarLongPressAnimation::draw`（vaddr `0x4d8100`，1232 B）。
    ///
    /// 顺序与指令一致：先判 `is_running`（`0x4d8110`，`nanos == 1e9` 直接返回），
    /// 再算 elapsed/angle 画**两条弧**（`0x4d8485` 黑、`0x4d84ed` 白），
    /// 最后判 `angle > 2π` 并写哨兵（`0x4d8503` / `0x4d850d`）。
    fn draw(&mut self) {
        #[cfg(not(feature = "player-build"))]
        { self.diagnostics.draw_calls += 1; }

        let Some(started) = self.started else { return };
        let pos = self.base().get_parent().unwrap().cast::<Control>().get_position();
        let size = self.base().get_parent().unwrap().cast::<Control>().get_size();
        let window_width = DisplayServer::singleton().window_get_size().x;
        let global_x = self.base().get_global_position().x;
        let geometry = lpa::geometry((pos.x, pos.y), (size.x, size.y), window_width, global_x);
        #[cfg(not(feature = "player-build"))]
        let probe = self.diagnostics.probe_elapsed.map(split_secs);
        #[cfg(feature = "player-build")]
        let probe: Option<(u64, u32)> = None;
        let (secs, nanos) = probe.unwrap_or_else(|| {
            let elapsed = started.elapsed();
            (elapsed.as_secs(), elapsed.subsec_nanos())
        });
        #[cfg(not(feature = "player-build"))]
        {
            self.diagnostics.last_center = Vector2::new(geometry.v8, geometry.y);
            self.diagnostics.elapsed = lpa::elapsed_secs(SpinState::started(0, 0), secs, nanos);
            self.diagnostics.last_angle = lpa::spin_angle(self.diagnostics.elapsed);
        }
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
                #[cfg(not(feature = "player-build"))]
                { self.diagnostics.arc_total += plan.len() as i64; }
            }
        }

        if finished {
            // `0x4d850d`：只写 nanos = 1e9（secs 原样保留）。
            self.started = None;
            #[cfg(not(feature = "player-build"))]
            { self.diagnostics.finished_count += 1; }
        }
    }
}

#[godot_api]
impl GraphwarLongPressAnimation {
    pub fn start(&mut self) {
        self.begin_press(Instant::now());
    }

    pub fn stop(&mut self) {
        self.release();
    }

    pub(crate) fn begin_press(&mut self, started: Instant) {
        self.started = Some(started);
        #[cfg(not(feature = "player-build"))]
        {
            self.diagnostics.probe_elapsed = None;
            self.diagnostics.elapsed = 0.0;
            self.diagnostics.last_angle = 0.0;
        }
    }

    pub(crate) fn release(&mut self) {
        self.started = None;
    }
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/graphwar_long_press_animation_diagnostics.rs");

// ---------------------------------------------------------------------------
// 单测（**不碰引擎**：只钉住「本类用的是哪份常量/算式」）
// ---------------------------------------------------------------------------
#[cfg(test)]
mod tests {
    use super::*;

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
