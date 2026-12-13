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

/// 一个源级方法在两侧的落点。`x86 = None` 表示 x86 侧没有可归属的独立函数。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Func {
    /// arm64 2.0.60 的源级方法名（未 strip 符号表里的真名）。
    pub name: &'static str,
    /// arm64 2.0.60 的地址。
    pub arm64: u32,
    /// arm64 的字节数（`.symtab` 的 `st_size`）。
    pub arm64_len: u32,
    /// x86-64 目标（2026-08-28）的 ELF 虚地址。
    pub x86: Option<u32>,
    /// x86 的字节数（到下一个函数入口的距离，含尾部对齐填充）。
    pub x86_len: u32,
    /// 怎么配上来的（一句话，便于复核）。
    pub how: &'static str,
}

/// 2.0.60（arm64）里真实存在的 5 个方法 —— **本模块权威名单**。
///
/// 真值来源：`.reference/steam/android-2.0.60/libgraphwarrust.so` 的 `.symtab`。
pub const FUNCTIONS: [Func; 5] = [
    Func {
        name: "remove_function",
        arm64: 0x0039_0a2c,
        arm64_len: 276,
        x86: Some(0x0049_8b70),
        x86_len: 256,
        how: "被调者：Node::queue_free + hashbrown::RawTable::remove_entry；比值 0.93",
    },
    Func {
        name: "update_function",
        arm64: 0x0039_0b40,
        arm64_len: 848,
        x86: Some(0x0049_8c70),
        x86_len: 992,
        how: "panic::Location 唯一锚（src/function_drawer.rs:45:38）+ 6 个被调者逐个相同；比值 1.17",
    },
    Func {
        name: "update_transform",
        arm64: 0x0039_0e90,
        arm64_len: 528,
        x86: Some(0x0049_9050),
        x86_len: 608,
        how: "被调者：set_width×2 / set_scale×2 / set_joint_mode×2；比值 1.15",
    },
    Func {
        name: "update_function_fade",
        arm64: 0x0039_10a0,
        arm64_len: 276,
        x86: Some(0x0049_92b0),
        x86_len: 272,
        how: "被调者：Line2D::set_default_color×1；比值 0.99",
    },
    Func {
        name: "draw",
        arm64: 0x0039_11b4,
        arm64_len: 560,
        x86: Some(0x0049_93c0),
        x86_len: 896,
        how: "0x4b6bd8 直接调用，0x499479 取点数，五次展开的读点与画圆，比值 1.60",
    },
];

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
pub const LEGACY_2024_ONLY: [&str; 2] = ["clear_functions", "set_z_index"];

/// `src/function_drawer.rs` 在目标 `.so` 里的**全部** `panic::Location`：**1 个**。
///
/// 字段：`(line, col, Location 结构体地址, 引用它的函数)`。
/// 结构体地址在 `.data.rel.ro`，`refs` 是**引用指令地址**（这里是 `0x498fd1` 那条
/// 越界分支的 `lea`）。
pub const LOCATIONS: [(u32, u32, u32, u32); 1] =
    [(45, 38, 0x0095_a270, 0x0049_8c70)];

/// 点的内存布局（**逐位**，`0x498f51`/`0x498f90`）：步长 16 字节，`x` 在 `+0`、`y` 在 `+8`，
/// **都是 f64**，进 `add_point` 前 `cvtsd2ss` 成 f32。
pub const POINT_STRIDE: usize = 16;
/// `x` 在点里的偏移（f64）。
pub const POINT_X_OFFSET: usize = 0;
/// `y` 在点里的偏移（f64）。
pub const POINT_Y_OFFSET: usize = 8;

/// 调 `Line2D::add_point` 时传的 index = `0xffffffff`（`esi`，`0x498fa6`）—— Godot 里
/// `add_point(position, index = -1)` 的"追加到末尾"。
pub const ADD_POINT_INDEX: i32 = -1;

/// 全二进制只有一个 `Line2D::add_point` 的 GOT 槽 `0x9bbf98`，调用点 **1 个**：
/// `0x498fab`（在 `update_function` 的追加循环里）。
pub const ADD_POINT_SLOT: u32 = 0x009b_bf98;
/// 唯一的 `add_point` 调用点。
pub const ADD_POINT_CALL_SITE: u32 = 0x0049_8fab;

/// 早期 Godot 探针的子节点数。原版的三个控件对应 `PLANE_CHILD_CLASSES`。
pub const CHILDREN_PER_PLANE: usize = 3;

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
pub fn append_window(written: usize, new_len: usize) -> Option<std::ops::Range<usize>> {
    if new_len <= written {
        None
    } else {
        Some(written..new_len)
    }
}

/// 按 `update_function` 的真实逻辑维护"每个 player id 已写入多少点"的模型。
///
/// 原版是一个 `HashMap<i32, (Gd<Line2D>, usize)>`（hashbrown，`self+0x20`）；
/// 这里用 `BTreeMap` 只是为了**确定性**（每条 key 的判定与原版无关顺序）。
/// 本模型**只**复刻"补哪些点"，不碰任何 Godot 类型。
#[derive(Debug, Default, Clone)]
pub struct CurveStore {
    written: std::collections::BTreeMap<i32, usize>,
}

impl CurveStore {
    /// 空表。
    pub fn new() -> Self {
        Self::default()
    }

    /// 一次 `update_function` 调用会 **`add_point` 几个点**。
    ///
    /// 首次出现某个 id 时原版会把 `written` 当 0（新建的 `Line2D` 没有点）。
    pub fn points_to_append(&self, player_id: i32, new_len: usize) -> usize {
        let written = self.written.get(&player_id).copied().unwrap_or(0);
        append_window(written, new_len).map(|r| r.len()).unwrap_or(0)
    }

    /// 提交一次 `update_function`：只有真的追加了才推进 `written`（原版两条路径都写回，
    /// 但只有在追加分支里才会写 —— 提前 return 的那条不写）。
    pub fn commit(&mut self, player_id: i32, new_len: usize) -> Option<std::ops::Range<usize>> {
        let written = self.written.get(&player_id).copied().unwrap_or(0);
        let w = append_window(written, new_len)?;
        self.written.insert(player_id, new_len);
        Some(w)
    }

    /// 当前的"已写入数"。
    pub fn written(&self, player_id: i32) -> Option<usize> {
        self.written.get(&player_id).copied()
    }

    /// 有多少条曲线（= 多少个 `Line2D` 子节点）。
    pub fn len(&self) -> usize {
        self.written.len()
    }

    /// 一条都没有。
    pub fn is_empty(&self) -> bool {
        self.written.is_empty()
    }
}

/// 按 [`FUNCTIONS`] 的名字查一条。
pub fn func(name: &str) -> Option<&'static Func> {
    FUNCTIONS.iter().find(|f| f.name == name)
}

/// 有 x86 地址的源级方法数。只有 `update_function` 带 Location，见 [`LOCATIONS`]。
pub fn anchored_in_x86() -> usize {
    FUNCTIONS.iter().filter(|f| f.x86.is_some()).count()
}

/// x86 与 arm64 的字节数比值，用于"同源"闸（`0.61–1.19`）。
pub fn size_ratio(f: &Func) -> Option<f64> {
    f.x86.map(|_| f.x86_len as f64 / f.arm64_len as f64)
}

// ---------------------------------------------------------------------------
// 活体纯 Rust 内核与彗星头绘制（Wave 4 Slice 2）
// ---------------------------------------------------------------------------

/// `Line2D::set_width` 实参（三平台一致）。
pub const LINE_WIDTH: f32 = 0.125;

/// `Line2D::set_joint_mode` 实参：`2` = `LineJointMode::ROUND`。
pub const LINE_JOINT_MODE_ROUND: i32 = 2;

/// `FunctionDrawer` 构造时的默认 `z_index`（随后由 `GraphwarPlane::init` 设为 `plane_z + 1`）。
pub const DEFAULT_Z_INDEX: i32 = 1;

/// `GraphwarPlane::draw` 揭示函数点时的速率（每 tick 30 点）。
pub const REVEAL_POINTS_PER_TICK: f64 = 30.0;

/// Linux 0x4b68d3 和 0x4b699c，两条缺失分支均返回红色（R 为低字节）。
pub const MISSING_OWNER_COLOR_PACKED: u32 = 255;

/// 0x4b6842..0x4b69d1。先按士兵查玩家，再按玩家查颜色。
pub(crate) fn function_color(
    id: u32,
    soldiers: &crate::graphwar_soldier_manager::SoldierTable,
    colors: &crate::graphwar_color_manager::GraphwarColorManager,
) -> u32 {
    soldiers
        .owner_of(id)
        .and_then(|owner| colors.color_of(owner))
        .map(|color| color.to_u32())
        .unwrap_or(MISSING_OWNER_COLOR_PACKED)
}

/// `FunctionDrawer::draw` 在每条曲线末端绘制的彗星头圆数量（5 个）。
pub const COMET_CIRCLE_COUNT: usize = 5;

/// 相邻两个彗星头圆在点列中的回退步长（5 个点）。
pub const COMET_CIRCLE_STEP: usize = 5;

/// 5 个彗星头圆从最前端向后的精确半径表（三平台一致）。
pub const COMET_CIRCLE_RADII: [f32; COMET_CIRCLE_COUNT] = [0.13, 0.12, 0.11, 0.10, 0.09];

/// `FunctionDrawer::draw` 传给 `draw_circle` 的 `filled` 参数。
pub const COMET_FILLED: bool = true;

/// `FunctionDrawer::draw` 传给 `draw_circle` 的 `width` 参数。
pub const COMET_WIDTH: f32 = -1.0;

/// `FunctionDrawer::draw` 传给 `draw_circle` 的 `antialiased` 参数。
pub const COMET_ANTIALIASED: bool = false;

/// 解包低 24 位 RGB 颜色（低字节 R、次字节 G、高字节 B，alpha 恒 1.0）。
#[inline]
pub fn unpack_rgb_color(packed: u32) -> [f32; 4] {
    [
        (packed & 255) as f32 / 255.0,
        ((packed >> 8) & 255) as f32 / 255.0,
        ((packed >> 16) & 255) as f32 / 255.0,
        1.0,
    ]
}

/// 根据小数 tick 与起飞 tick 计算本帧应当揭示的点数：`min(total, trunc((ftick - active_tick) * 30))`。
#[inline]
pub fn revealed_point_count(
    fractional_tick: f64,
    active_tick: u32,
    total_points: usize,
) -> usize {
    let elapsed = fractional_tick - active_tick as f64;
    let raw = if elapsed.is_finite() && elapsed > 0.0 {
        (elapsed * REVEAL_POINTS_PER_TICK) as usize
    } else {
        0
    };
    raw.min(total_points)
}

/// `FunctionDrawer::draw` 为单条曲线末端生成的单个彗星头圆原语。
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct CometCircle {
    pub pos: (f32, f32),
    pub radius: f32,
    pub color: [f32; 4],
}

/// Linux 0x499486..0x49971c。每一档先减去偏移，出现负下标即停止。
pub fn comet_head_samples(count: usize) -> impl Iterator<Item = (usize, f32)> {
    COMET_CIRCLE_RADII.into_iter().enumerate().map_while(move |(i, radius)| {
        let index = count.checked_sub(1 + COMET_CIRCLE_STEP * i)?;
        Some((index, radius))
    })
}

/// 直接使用曲线当前的 RGBA，包含 `update_function_fade` 写入的透明度。
pub fn comet_head_circles(points: &[(f32, f32)], color: [f32; 4]) -> Vec<CometCircle> {
    comet_head_samples(points.len())
        .map(|(index, radius)| CometCircle { pos: points[index], radius, color })
        .collect()
}

/// `FunctionDrawerCore` 面向引擎（或测试记录器）的宿主接缝。
pub trait FunctionDrawerHost {
    /// 构造一条 `Line2D`、设好默认颜色与 `z_index` 并挂入父平面，返回句柄。
    fn create_line(&mut self, color: [f32; 4], z_index: i32) -> u64;
    /// 向指定 `Line2D` 追加点（`index` 恒传 [`ADD_POINT_INDEX`] = `-1`）。
    fn add_line_point(&mut self, line_handle: u64, pos: (f32, f32), index: i32);
    /// 更新 `Line2D` 默认颜色（供 `update_function_fade` 改写透明度）。
    fn set_line_default_color(&mut self, line_handle: u64, color: [f32; 4]);
    /// 更新 `Line2D` 的 `z_index`。
    fn set_line_z_index(&mut self, line_handle: u64, z_index: i32);
    /// 更新 `Line2D` 的位置、线宽、缩放与接点样式。
    fn set_line_transform(
        &mut self,
        line_handle: u64,
        position: (f32, f32),
        width: f32,
        scale: (f32, f32),
        joint_mode: i32,
    );
    /// 销毁 `Line2D` 子节点（`queue_free`）。
    fn queue_free_line(&mut self, line_handle: u64);
    /// 在父平面画布上绘制彗星头圆（`CanvasItem::draw_circle`）。
    fn draw_circle(
        &mut self,
        pos: (f32, f32),
        radius: f32,
        color: [f32; 4],
        filled: bool,
        width: f32,
        antialiased: bool,
    );
}

#[derive(Clone, Debug)]
struct FunctionLineEntry {
    handle: u64,
    color: [f32; 4],
    points: Vec<(f32, f32)>,
    written: usize,
}

/// 原版 `FunctionDrawer` 的活体纯 Rust 内核（普通字段结构体，非 `GodotClass`）。
///
/// 管理每名士兵的 `Line2D` 句柄、当前颜色（含淡出透明度）与已写入点数，
/// 并直接对接活体 `GraphwarFunctionManager` / `SoldierTable` / `GraphwarColorManager`。
#[derive(Clone, Debug)]
pub struct FunctionDrawerCore {
    lines: std::collections::HashMap<u32, FunctionLineEntry>,
    z_index: i32,
}

impl Default for FunctionDrawerCore {
    fn default() -> Self {
        Self::new()
    }
}

impl FunctionDrawerCore {
    /// 构造空的 `FunctionDrawerCore`（默认 `z_index = 1`）。
    pub fn new() -> Self {
        Self {
            lines: std::collections::HashMap::new(),
            z_index: DEFAULT_Z_INDEX,
        }
    }

    /// 当前保存的 `z_index`。
    pub fn z_index(&self) -> i32 {
        self.z_index
    }

    /// 设置 `z_index` 并同步更新所有已建 `Line2D` 子节点。
    pub fn set_z_index(&mut self, z_index: i32, host: &mut dyn FunctionDrawerHost) {
        self.z_index = z_index;
        for entry in self.lines.values() {
            host.set_line_z_index(entry.handle, z_index);
        }
    }

    /// 当前正在绘制的全部士兵/函数 ID（有序）。
    pub fn get_all_functions(&self) -> Vec<u32> {
        let mut ids: Vec<_> = self.lines.keys().copied().collect();
        ids.sort_unstable();
        ids
    }

    /// 当前维护的 `Line2D` 数量。
    pub fn line_count(&self) -> usize {
        self.lines.len()
    }

    /// 某条曲线已写入的点数。
    pub fn written_points(&self, entity_id: u32) -> Option<usize> {
        self.lines.get(&entity_id).map(|e| e.written)
    }

    /// 某条曲线当前保存的 RGBA 颜色（含最新淡出透明度）。
    pub fn color_of(&self, entity_id: u32) -> Option<[f32; 4]> {
        self.lines.get(&entity_id).map(|e| e.color)
    }

    /// 增量追加函数曲线点：仅补 `points[written..new_len]`，不变短、不重画。
    ///
    /// 若 `new_len > points.len()`，按原版切片越界语义触发 panic。
    pub fn update_function(
        &mut self,
        entity_id: u32,
        points: &[(f64, f64)],
        new_len: usize,
        packed_color: u32,
        host: &mut dyn FunctionDrawerHost,
    ) -> usize {
        if !self.lines.contains_key(&entity_id) {
            let color = unpack_rgb_color(packed_color);
            let handle = host.create_line(color, self.z_index);
            self.lines.insert(
                entity_id,
                FunctionLineEntry {
                    handle,
                    color,
                    points: Vec::new(),
                    written: 0,
                },
            );
        }

        let entry = self.lines.get_mut(&entity_id).expect("line entry ensured");
        let Some(window) = append_window(entry.written, new_len) else {
            return 0;
        };

        let slice = &points[window];
        for &(x, y) in slice {
            let pt = (x as f32, y as f32);
            entry.points.push(pt);
            host.add_line_point(entry.handle, pt, ADD_POINT_INDEX);
        }
        entry.written = new_len;
        slice.len()
    }

    /// 更新指定曲线的透明度，同时写回内部颜色缓存（供 `draw` 彗星头继承）与 `Line2D`。
    pub fn update_function_fade(
        &mut self,
        entity_id: u32,
        alpha: f64,
        host: &mut dyn FunctionDrawerHost,
    ) -> bool {
        let Some(entry) = self.lines.get_mut(&entity_id) else {
            return false;
        };
        entry.color[3] = alpha as f32;
        host.set_line_default_color(entry.handle, entry.color);
        true
    }

    /// 移除并 `queue_free` 单条曲线。
    pub fn remove_function(
        &mut self,
        entity_id: u32,
        host: &mut dyn FunctionDrawerHost,
    ) -> bool {
        let Some(entry) = self.lines.remove(&entity_id) else {
            return false;
        };
        host.queue_free_line(entry.handle);
        true
    }

    /// 清空并 `queue_free` 全部曲线（供 `GraphwarPlane::clear_state` 与断线分支调用）。
    pub fn clear_functions(&mut self, host: &mut dyn FunctionDrawerHost) -> usize {
        let count = self.lines.len();
        for entry in self.lines.values() {
            host.queue_free_line(entry.handle);
        }
        self.lines.clear();
        count
    }

    /// 对所有曲线应用棋盘变换：居中 `(cx, cy)`、线宽 `0.125`、缩放 `(±scale, -scale)`、圆角接点 `2`。
    pub fn update_transform(
        &self,
        cx: f32,
        cy: f32,
        scale: f32,
        flip_x: bool,
        host: &mut dyn FunctionDrawerHost,
    ) -> usize {
        let sx = if flip_x { -scale } else { scale };
        let sy = -scale;
        for entry in self.lines.values() {
            host.set_line_transform(
                entry.handle,
                (cx, cy),
                LINE_WIDTH,
                (sx, sy),
                LINE_JOINT_MODE_ROUND,
            );
        }
        self.lines.len()
    }

    /// 执行原版 `FunctionDrawer::draw`：在每条曲线末端绘制最多 5 个递减半径的彗星头圆。
    pub fn draw(&self, host: &mut dyn FunctionDrawerHost) -> usize {
        let mut total = 0;
        for entry in self.lines.values() {
            for circle in comet_head_circles(&entry.points, entry.color) {
                host.draw_circle(
                    circle.pos,
                    circle.radius,
                    circle.color,
                    COMET_FILLED,
                    COMET_WIDTH,
                    COMET_ANTIALIASED,
                );
                total += 1;
            }
        }
        total
    }

    /// 按原版 `GraphwarPlane::draw` 的活体容器读取逻辑，从管理器同步活跃曲线、点揭示与淡出。
    pub fn sync_from_function_manager(
        &mut self,
        func_mgr: &crate::graphwar_function_manager::GraphwarFunctionManager,
        soldiers: &crate::graphwar_soldier_manager::SoldierTable,
        colors: &crate::graphwar_color_manager::GraphwarColorManager,
        tick: u32,
        fractional_tick: f64,
        host: &mut dyn FunctionDrawerHost,
    ) -> usize {
        let active = func_mgr.get_active_functions_on_tick(tick);
        let existing = self.get_all_functions();
        for id in existing {
            if !active.contains(&id) {
                self.remove_function(id, host);
            }
        }

        let mut appended = 0;
        for id in active {
            let data = func_mgr.data.lock().expect("function data mutex poisoned");
            let (Some(points), Some(active_tick)) = (
                data.get_function_points(id),
                data.get_function_active_tick(id),
            ) else {
                continue;
            };
            let new_len = revealed_point_count(fractional_tick, active_tick, points.len());
            let packed_color = function_color(id, soldiers, colors);
            appended += self.update_function(id, points, new_len, packed_color, host);
            let fade = data.get_function_fade_on_tick(id, tick);
            self.update_function_fade(id, fade, host);
        }
        appended
    }
}


// ===========================================================================
// Godot 绑定与单节点探针
// ===========================================================================
#[cfg(feature = "gdext-bindings")]
mod node_class {
//! 原版将 `FunctionDrawer` 作为棋盘的 Rust 字段。此绑定暂借一个 `Control` 挂线、
//! 画彗星头并暴露独立探针。原版节点与绑定层的区别见 `docs/16-client.md` §90。
//!
//! `update_function` 接收整段 f64 切片和独立的 `new_len`。只把新增点窄化到
//! `Vector2`。GDScript 探针的 `PackedVector2Array` 已经是 f32。
//! 实机线色由士兵所属玩家决定，层级为棋盘 z+1，建线时一起写入。
//! 曲线本体靠 `add_point` 追加，彗星头只读 [`function_drawer::comet_head_samples`]
//! 给出的至多五个点。`0x498b70` 的 `queue_free` 和删表需在同一轮完成。
//!
//! # 怎么打开
//!
//! ```text
//! cargo build --features gdext-bindings
//! cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
//! godot --headless --path client --import
//! godot --headless --path client --script res://tools/function_drawer_check.gd
//! ```
//!
//! 默认**关闭**：不打开 `gdext-bindings` 时本文件整个不参与编译，crate 仍然零依赖。
//!
//! # 暴露给 GDScript 的契约
//!
//! ```text
//! FunctionDrawer : Control
//!   update_function(player_id: int, points: PackedVector2Array, color: int) -> int
//!                                    # 建/取该 id 的 Line2D，**只**补 points[written..len]；
//!                                    # 变短时一个点都不加；返回本次补了几个点（-1 = id 越界被拒）
//!   remove_function(player_id: int) -> bool                # queue_free 那条线并从表里删
//!   update_transform(x: float, y: float, scale: Vector2, flip: bool) -> int
//!                                    # 对每条线 set_position/set_width(0.125)/set_scale(±scale)
//!                                    # /set_joint_mode(2)；返回动了几条线
//!   update_function_fade(player_id: int, alpha: float) -> float
//!                                    # 覆写 value 里 Color 的 alpha，写回，再 set_default_color；
//!                                    # 返回生效的 alpha（-1.0 = 无此 id）
//!
//!   function_count() -> int                        # 表里有几条曲线（= 几个 Line2D 子节点）
//!   point_count(player_id: int) -> int             # Line2D::get_point_count()（-1 = 无此 id）
//!   written(player_id: int) -> int                 # value 里的"已写入数"（-1 = 无此 id）
//!   stored_alpha(player_id: int) -> float          # value 里 Color 的 alpha（-1.0 = 无此 id）
//!   line_instance_id(player_id: int) -> int        # 那条 Line2D 的 instance id（-1 = 无此 id）
//!
//!   add_point_total() / created_line_total() / removed_line_total() -> int
//!   rejected_call_total() / transform_line_total() / fade_call_total() -> int
//! ```
//!
//! 后面这 6 个计数是**观测点**：`add_point_total` 是**我方**调了几次 `add_point`
//! （不是引擎侧钩子——Godot 的 `Line2D::add_point` 没有信号可连），它只用来对
//! "本次追加了几个点"，真正证明"没重画"的是 `get_point_position(0)` 仍是旧值。
//!
//! # 写这种类必须知道的几条（与 §38.4 / §41.6 同一套，这里只记与本类有关的）
//!
//! 1. **`base_mut()` 是独占借用** ⇒ 建节点那段要先 `create_line()`（内部 `base_mut()`），
//!    等它的借用结束再 `self.lines.get_mut()`。本类比 `EntityDrawer` 好办：建节点只发生在
//!    "表里没有这个 id"时，两条路径不会交叉。
//! 2. **`Gd<Node>` 不保活**：`Line2D` 归本类（父节点）所有，`Gd` 存在表里只是句柄；
//!    `queue_free` 之后**必须**同时从表里删（否则下一次 `add_point` 会碰野句柄 ⇒ `1337` + 卡死）。
//! 3. **树外 `add_child` 只记父子关系**：`--script` 模式的 `_initialize()` 跑在根节点进树之前，
//!    本类不依赖子节点的 `_ready` / `_process`（它们没有这两个虚方法）。
//! 4. **不用写 `set_process(true)`**，本类也没有 `_process`。
//! 5. **`add_point` 的 index = `-1` 要显式传**（`add_point_ex(p).index(ADD_POINT_INDEX)`）：
//!    gdext 的 `add_point()` 恰好也用 `-1` 当默认值，但那**不是**证据；原版是 `esi = 0xffffffff`，
//!    所以常量必须来自 [`function_drawer::ADD_POINT_INDEX`]，不能靠默认值。



use std::collections::HashMap;

use godot::classes::line_2d::LineJointMode;
use godot::classes::{Control, IControl, Line2D, Node};
use godot::prelude::*;

use crate::function_drawer::{self, ADD_POINT_INDEX, LINE_WIDTH};

/// `Line2D::set_joint_mode` 的实参：**2** = `LINE_JOINT_ROUND`。
///
/// 观测：`0x499158` / `0x49925a` 的 `mov esi, 0x2`，紧跟着就是槽 `0x9bbfa8`（`set_joint_mode`）。
pub const LINE_JOINT_MODE: LineJointMode = LineJointMode::ROUND;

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
struct Curve {
    /// 那条 `Line2D` 子节点（原版 value 的 +0x00/+0x08）。
    line: Gd<Line2D>,
    /// 建节点时用的颜色（原版 value 的 +0x10；`update_function_fade` 改它）。
    color: Color,
    /// 已经 `add_point` 进去几个点（原版 value 的 +0x20）。
    written: usize,
}

/// `FunctionDrawer`：每个 player id 一条 `Line2D`，`update_function` **增量追加**点。
#[derive(GodotClass)]
#[class(base = Control)]
pub struct FunctionDrawer {
    base: Base<Control>,

    /// 原版 `HashMap<i32, (Gd<Line2D>, Color, usize)>`（hashbrown）。
    ///
    /// 偏移：`RawTable` 在 `self+0x00`（`[self]` = ctrl、`[self+8]` = bucket_mask、
    /// `[self+0x10]` / `[self+0x18]` = growth_left / items），`self+0x20` 是交给
    /// `0x47dec0`（SipHash）的 hash state，`[self+0x40]` 是 z_index。
    ///
    /// Linux 0x4bdfaa 取条数，0x4bdfe0 按桶遍历，0x4971e0 重置控制字节并保留桶。
    lines: HashMap<i32, Curve>,

    /// 曲线节点层序（独立模式默认 0，活体平面挂载时同步为平面层序加一）。
    line_z_index: i32,

    /// 累计调了几次 `Line2D::add_point`（我方计数，见文件头契约那一段）。
    add_point_total: i64,
    /// 累计建了几条 `Line2D`。
    created_line_total: i64,
    /// 累计 `remove_function` 掉了几条。
    removed_line_total: i64,
    /// 累计被拒的调用（id 超出 i32 / 表里没这个 id）。
    rejected_call_total: i64,
    /// `update_transform` 累计动了几条线。
    transform_line_total: i64,
    /// `update_function_fade` 生效了几次。
    fade_call_total: i64,
}

/// 原版的 `& 0xff` / `>> 8` / `>> 0x10` 三个字节 ÷ 255.0 → `Color(r, g, b, 1)`（`0x498d74`–`0x498da1`）。
///
/// 入参是 GDScript 的 `int`（i64）：**只取低 24 位**，与 `r9d`（低 32 位寄存器）一致。
fn color_from_packed(packed: i64) -> Color {
    let bits = packed as u64;
    let r = (bits & 0xff) as f32 / 255.0;
    let g = ((bits >> 8) & 0xff) as f32 / 255.0;
    let b = ((bits >> 16) & 0xff) as f32 / 255.0;
    Color::from_rgba(r, g, b, 1.0)
}

#[godot_api]
impl IControl for FunctionDrawer {
    fn init(base: Base<Control>) -> Self {
        Self {
            base,
            lines: HashMap::new(),
            line_z_index: 0,
            add_point_total: 0,
            created_line_total: 0,
            removed_line_total: 0,
            rejected_call_total: 0,
            transform_line_total: 0,
            fade_call_total: 0,
        }
    }

    fn draw(&mut self) {
        if self.line_z_index == 0 || self.lines.is_empty() {
            return;
        }
        // 先复制句柄，让画布借用和 lines 的借用分开。每条线最多读取五个点。
        let lines: Vec<_> = self.lines.values().map(|c| (c.line.clone(), c.color)).collect();
        let mut base = self.base_mut();
        for (line, color) in lines {
            let count = line.get_point_count();
            if count <= 0 {
                continue;
            }
            base.draw_set_transform_ex(line.get_position())
                .rotation(0.0)
                .scale(line.get_scale())
                .done();
            for (index, radius) in function_drawer::comet_head_samples(count as usize) {
                let pos = line.get_point_position(index as i32);
                base.draw_circle_ex(pos, radius, color)
                    .filled(function_drawer::COMET_FILLED)
                    .width(function_drawer::COMET_WIDTH)
                    .antialiased(function_drawer::COMET_ANTIALIASED)
                    .done();
            }
        }
        base.draw_set_transform_ex(Vector2::ZERO)
            .rotation(0.0)
            .scale(Vector2::ONE)
            .done();
    }
}

#[godot_api]
impl FunctionDrawer {
    /// GDScript 单节点探针的入参已经窄化到 f32。实机场景从管理器借用 f64 切片。
    #[func(rename = update_function)]
    fn update_function_packed(&mut self, player_id: i64, points: PackedVector2Array, color: i64) -> i64 {
        let Ok(id) = i32::try_from(player_id) else {
            self.rejected_call_total += 1;
            return -1;
        };
        let pts: Vec<_> = points.as_slice().iter().map(|p| (f64::from(p.x), f64::from(p.y))).collect();
        self.update_function(id, &pts, pts.len(), color as u32) as i64
    }

    /// 0x4b6354..0x4b63a2 在删除前先收集绘制器里已有的键。
    pub(crate) fn get_all_functions(&self) -> Vec<i32> {
        self.lines.keys().copied().collect()
    }

    /// Linux 0x498c70。rdx/rcx 是完整切片，r8 独立传入本帧的显示长度。
    /// 0x498d5a 的提前返回保留旧点与颜色。只在 add_point 前窄化新增点。
    pub(crate) fn update_function(
        &mut self,
        id: i32,
        points: &[(f64, f64)],
        new_len: usize,
        color: u32,
    ) -> usize {
        if !self.lines.contains_key(&id) {
            self.create_line(id, i64::from(color));
        }
        let curve = self.lines.get_mut(&id).expect("line just created");
        let Some(window) = function_drawer::append_window(curve.written, new_len) else {
            return 0;
        };
        let slice = &points[window];
        for &(x, y) in slice {
            curve.line
                .add_point_ex(Vector2::new(x as f32, y as f32))
                .index(ADD_POINT_INDEX)
                .done();
        }
        curve.written = new_len;
        self.add_point_total += slice.len() as i64;
        if self.line_z_index != 0 {
            self.base_mut().queue_redraw();
        }
        slice.len()
    }

    /// 0x498d68..0x498e49。颜色和层级都在首次建线时设置。
    fn create_line(&mut self, id: i32, packed_color: i64) {
        let color = color_from_packed(packed_color);
        let mut line = Line2D::new_alloc();
        line.set_default_color(color);
        if self.line_z_index != 0 {
            line.set_z_index(self.line_z_index);
        }
        let node: Gd<Node> = line.clone().upcast();
        self.base_mut().add_child(&node);
        self.created_line_total += 1;
        self.lines.insert(id, Curve { line, color, written: 0 });
    }

    /// 删一条曲线：`Node::queue_free` + 从表里删（原版 `0x498b70`）。
    ///
    /// 返回是否真删了。**必须两件事一起做**：只 `queue_free` 不删表 ⇒ 下次 `add_point` 碰野句柄。
    ///
    /// ⚠️ `pub` 同上：原版唯一的调用者是 `GraphwarPlane::draw`（`0x4b6418`）。
    #[func]
    pub fn remove_function(&mut self, player_id: i64) -> bool {
        let Ok(id) = i32::try_from(player_id) else {
            self.rejected_call_total += 1;
            return false;
        };
        let Some(curve) = self.lines.remove(&id) else {
            self.rejected_call_total += 1;
            return false;
        };
        let mut line = curve.line;
        line.queue_free();
        self.removed_line_total += 1;
        if self.line_z_index != 0 {
            self.base_mut().queue_redraw();
        }
        true
    }

    /// 设置曲线绘制层与子节点层序，并同步更新当前所有已建 `Line2D`。
    #[func]
    pub fn set_line_z_index(&mut self, z_index: i64) {
        let z = z_index.clamp(i32::MIN as i64, i32::MAX as i64) as i32;
        self.line_z_index = z;
        for curve in self.lines.values_mut() {
            curve.line.set_z_index(z);
        }
        self.base_mut().set_z_index(z);
        self.base_mut().queue_redraw();
    }

    /// 清空并释放全部曲线子节点，返回清掉的条数。
    #[func]
    pub fn clear_functions(&mut self) -> i64 {
        let removed = self.lines.len() as i64;
        for curve in self.lines.values_mut() {
            curve.line.queue_free();
        }
        self.lines.clear();
        self.removed_line_total += removed;
        removed
    }

    /// 读回某条曲线当前已落到 `Line2D` 上的全部点（棋盘坐标）。
    #[func]
    pub fn points_of(&self, player_id: i64) -> PackedVector2Array {
        let mut out = PackedVector2Array::new();
        let Ok(id) = i32::try_from(player_id) else {
            return out;
        };
        let Some(curve) = self.lines.get(&id) else {
            return out;
        };
        let count = curve.line.get_point_count();
        for i in 0..count {
            out.push(curve.line.get_point_position(i));
        }
        out
    }

    /// 每条线摆位置 + 设宽度 / 缩放 / 接点样式（原版 `update_transform`，x86 `0x499050`）。
    ///
    /// 观测到的循环体（每条线 4 个调用，顺序如下）：
    ///
    /// ```text
    /// set_position(Vector2(x, y))        ; 0x9bb230，取两个 f32 入参
    /// set_width(0.125)                   ; 0x9bbfa0，实参见 LINE_WIDTH
    /// set_scale(±Vector2)                ; 0x9bb238；flip 为真时 xmm2 与 0x19e880 的
    ///                                    ; 四个 -0.0 做 pxor ⇒ 两个分量都取负
    /// set_joint_mode(2)                  ; 0x9bbfa8，实参见 LINE_JOINT_MODE
    /// ```
    ///
    /// ⚠️ **三个入参的含义未知**：`x`/`y` 按被调者 `set_position` 的用法命名，`scale` / `flip`
    /// 是形状（`xmm2` / `esi`）的直接翻译。原版的调用方（`GraphwarPlane::draw`）传什么，
    /// 本切片没接（没有 `GraphwarFunctionManager`）。
    ///
    /// 返回动了几条线（= 表长）。
    #[func]
    fn update_transform(&mut self, x: f64, y: f64, scale: Vector2, flip: bool) -> i64 {
        let s = if flip {
            Vector2::new(-scale.x, -scale.y)
        } else {
            scale
        };
        let position = Vector2::new(x as f32, y as f32);

        let mut touched = 0i64;
        for curve in self.lines.values_mut() {
            curve.line.set_position(position);
            curve.line.set_width(LINE_WIDTH);
            curve.line.set_scale(s);
            curve.line.set_joint_mode(LINE_JOINT_MODE);
            touched += 1;
        }
        self.transform_line_total += touched;
        if self.line_z_index != 0 && touched > 0 {
            self.base_mut().queue_redraw();
        }
        touched
    }

    /// 改某条曲线的透明度（原版 `update_function_fade`，x86 `0x4992b0`）。
    ///
    /// 原版只做三件事：把 `alpha as f32` 写进 value 里那个 `Color` 的第 4 个 f32
    /// （`0x499377` 的 `movss [……-0xc]`，即 Color 的 alpha 车道），把整份 `Color` 写回 entry，
    /// 再 `set_default_color(那个 Color)`（`0x4993a3`）。
    ///
    /// 返回生效的 alpha（-1.0 = 表里没这个 id）。
    #[func]
    pub(crate) fn update_function_fade(&mut self, player_id: i64, alpha: f64) -> f64 {
        let Ok(id) = i32::try_from(player_id) else {
            self.rejected_call_total += 1;
            return -1.0;
        };
        let Some(curve) = self.lines.get_mut(&id) else {
            self.rejected_call_total += 1;
            return -1.0;
        };
        // 原版不夹取：`cvtsd2ss` 直接窄化（f64 → f32 的饱和语义也照 Rust 的 `as`）。
        curve.color.a = alpha as f32;
        let color = curve.color;
        let mut line = curve.line.clone();
        line.set_default_color(color);
        self.fade_call_total += 1;
        if self.line_z_index != 0 {
            self.base_mut().queue_redraw();
        }
        color.a as f64
    }

    /// 表里有几条曲线（= 有几个 `Line2D` 子节点）。
    #[func]
    fn function_count(&self) -> i64 {
        self.lines.len() as i64
    }

    /// 第 `player_id` 条曲线现在有几个点（`Line2D::get_point_count`）。无此 id 返回 -1。
    #[func]
    fn point_count(&self, player_id: i64) -> i64 {
        let Ok(id) = i32::try_from(player_id) else {
            return -1;
        };
        match self.lines.get(&id) {
            Some(c) => c.line.get_point_count() as i64,
            None => -1,
        }
    }

    /// value 里的"已写入数"。无此 id 返回 -1。
    #[func]
    pub(crate) fn written(&self, player_id: i64) -> i64 {
        let Ok(id) = i32::try_from(player_id) else {
            return -1;
        };
        match self.lines.get(&id) {
            Some(c) => c.written as i64,
            None => -1,
        }
    }

    /// value 里那个 `Color` 的 alpha。无此 id 返回 -1.0。
    #[func]
    fn stored_alpha(&self, player_id: i64) -> f64 {
        let Ok(id) = i32::try_from(player_id) else {
            return -1.0;
        };
        match self.lines.get(&id) {
            Some(c) => c.color.a as f64,
            None => -1.0,
        }
    }

    /// 那条 `Line2D` 的 instance id（GDScript 侧用它从子节点里认人）。无此 id 返回 -1。
    #[func]
    fn line_instance_id(&self, player_id: i64) -> i64 {
        let Ok(id) = i32::try_from(player_id) else {
            return -1;
        };
        match self.lines.get(&id) {
            Some(c) => c.line.instance_id().to_i64(),
            None => -1,
        }
    }

    /// 累计调了几次 `Line2D::add_point`（**我方**计数）。
    #[func]
    fn add_point_total(&self) -> i64 {
        self.add_point_total
    }

    /// 累计建了几条 `Line2D`。
    #[func]
    fn created_line_total(&self) -> i64 {
        self.created_line_total
    }

    /// 累计删了几条曲线。
    #[func]
    fn removed_line_total(&self) -> i64 {
        self.removed_line_total
    }

    /// 累计被拒的调用（id 越界 / 无此 id）。
    #[func]
    fn rejected_call_total(&self) -> i64 {
        self.rejected_call_total
    }

    /// `update_transform` 累计动了几条线。
    #[func]
    fn transform_line_total(&self) -> i64 {
        self.transform_line_total
    }

    /// `update_function_fade` 生效了几次。
    #[func]
    fn fade_call_total(&self) -> i64 {
        self.fade_call_total
    }
}

// ---------------------------------------------------------------------------
// 单测（**不碰引擎**：只钉住「本类用的是哪份常量/算式」，不发明第二份）
// ---------------------------------------------------------------------------
//
// 真正的验收在 `client/tools/function_drawer_check.gd`（headless，真引擎 + 真 `Line2D`）。
// 这里钉三件容易悄悄跑偏的事：追加窗口、打包颜色 -> Color 的字节序、宽度常量。

#[cfg(test)]
mod tests {
    use super::*;
    use godot::obj::EngineEnum;

    /// 增量追加的判定就是 `append_window`：10 → 12 只补 2 个，12 → 5 一个都不补。
    #[test]
    fn append_window_is_the_only_increment_rule() {
        assert_eq!(function_drawer::append_window(0, 10), Some(0..10));
        assert_eq!(function_drawer::append_window(10, 12), Some(10..12));
        assert_eq!(
            function_drawer::append_window(10, 12).map(|r| r.len()),
            Some(2),
            "10 → 12 只补 2 个点（不是重画 12 个）"
        );
        assert_eq!(function_drawer::append_window(12, 12), None, "相等也不补");
        assert_eq!(function_drawer::append_window(12, 5), None, "变短一个点都不补");
        assert_eq!(function_drawer::append_window(0, 0), None);
    }

    /// `add_point` 的 index 取自纯逻辑（原版 `esi = 0xffffffff`），不是 gdext 的默认值。
    #[test]
    fn add_point_index_comes_from_the_pure_module() {
        assert_eq!(ADD_POINT_INDEX, -1);
        assert_eq!(ADD_POINT_INDEX as u32, 0xffff_ffff, "原版 esi = 0xffffffff");
    }

    /// 打包色 -> `Color`：**低字节是 R**（`0x498d74`–`0x498da1`），alpha 恒 1。
    #[test]
    fn packed_color_low_byte_is_red() {
        let c = color_from_packed(0x11_22_33);
        assert!((c.r - 0x33 as f32 / 255.0).abs() < 1e-6, "r = 低字节 = 0x33");
        assert!((c.g - 0x22 as f32 / 255.0).abs() < 1e-6, "g = 次字节 = 0x22");
        assert!((c.b - 0x11 as f32 / 255.0).abs() < 1e-6, "b = 第三字节 = 0x11");
        assert!((c.a - 1.0).abs() < 1e-6, "alpha 恒 1（原版常量槽 0x19cf70 的尾车道）");
        // 低字节=R ⇒ `0x0000ff` 才是纯红，`0xff0000` 是纯蓝
        // （写成 `0xRRGGBB` 的直觉会反过来；headless 脚本里那条断言是同口径）。
        let red = color_from_packed(0x00_00_ff);
        assert!((red.r - 1.0).abs() < 1e-6, "0x0000ff → 纯红，r={}", red.r);
        assert!(red.g.abs() < 1e-6 && red.b.abs() < 1e-6);
        let blue = color_from_packed(0xff_00_00);
        assert!((blue.b - 1.0).abs() < 1e-6, "0xff0000 → 纯蓝，b={}", blue.b);
        assert!(blue.r.abs() < 1e-6 && blue.g.abs() < 1e-6);
        // 只取低 24 位：高位（含 i64 的符号扩展）不进颜色。
        let high = color_from_packed(0x1234_5678_9abc_deff_u64 as i64);
        assert!((high.r - 1.0).abs() < 1e-6, "r={}", high.r);
        assert!((high.g - 0xde as f32 / 255.0).abs() < 1e-6, "g={}", high.g);
        assert!((high.b - 0xbc as f32 / 255.0).abs() < 1e-6, "b={}", high.b);
    }

    /// 宽度常量是 `.rodata 0x1baff8` 那 4 个字节：`00 00 00 3e` = `0x3e000000` = 0.125。
    #[test]
    fn line_width_is_the_bit_pattern_from_rodata() {
        assert_eq!(LINE_WIDTH.to_bits(), 0x3e00_0000);
        assert!((LINE_WIDTH - 0.125).abs() < f32::EPSILON);
        // 接点样式 = 2（`mov esi, 0x2`）。
        assert_eq!(LINE_JOINT_MODE, LineJointMode::ROUND);
        assert_eq!(LineJointMode::ROUND.ord(), 2);
    }
}
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;
