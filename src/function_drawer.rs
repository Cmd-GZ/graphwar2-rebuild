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
        .get_soldier_owner(id)
        .and_then(|owner| colors.get_color(owner))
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
mod live {
//! 函数表作为 Rust 字段存于 GraphwarPlane 内。Line2D 归属棋盘。
//! 圆形的半径与采样顺序见 tools/function_drawer_oracle.py，
//! 父节点、层序和零长度建线见 tools/plane_init_oracle.py。

use std::collections::HashMap;

use godot::classes::line_2d::LineJointMode;
use godot::classes::{Control, Line2D};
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

/// GraphwarPlane 内的绘制状态。Linux 0x4b7380、Android 0x4bd73c 返回的棋盘
/// 在 +0x80 放表、+0xb0 放棋盘句柄、+0xc0 放曲线层序。两个版本的空表
/// 均可直接传给 update_function。见 tools/plane_init_oracle.py。
pub struct FunctionDrawer {
    lines: HashMap<i32, Curve>,
    parent: Gd<Control>,
    line_z_index: i32,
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

impl FunctionDrawer {
    pub(crate) fn new(parent: Gd<Control>, line_z_index: i32) -> Self {
        Self { lines: HashMap::new(), parent, line_z_index }
    }

    pub(crate) fn get_all_functions(&self) -> Vec<i32> {
        self.lines.keys().copied().collect()
    }

    /// Linux 0x498c70。第一次访问就向棋盘添加 Line2D，零个可见点也建线。
    /// 在 f64 点列上切片，只有新增坐标会窄化为 Vector2。
    pub(crate) fn update_function(
        &mut self,
        id: i32,
        points: &[(f64, f64)],
        new_len: usize,
        color: u32,
    ) -> usize {
        let curve = self.lines.entry(id).or_insert_with(|| {
            let color = color_from_packed(i64::from(color));
            let mut line = Line2D::new_alloc();
            line.set_default_color(color);
            line.set_z_index(self.line_z_index);
            self.parent.add_child(&line);
            Curve { line, color, written: 0 }
        });
        let Some(window) = function_drawer::append_window(curve.written, new_len) else {
            return 0;
        };
        let slice = &points[window];
        for &(x, y) in slice {
            curve.line.add_point_ex(Vector2::new(x as f32, y as f32)).index(ADD_POINT_INDEX).done();
        }
        curve.written = new_len;
        slice.len()
    }

    /// Linux 0x498b70。先从表中删除，节点在帧末释放。
    pub(crate) fn remove_function(&mut self, id: i32) -> bool {
        if let Some(mut curve) = self.lines.remove(&id) {
            curve.line.queue_free();
            true
        } else {
            false
        }
    }

    /// Linux 0x499050。棋盘每次调用一次，已有线条逐条写属性。
    pub(crate) fn update_transform(&mut self, x: f32, y: f32, scale: f32, flip: bool) -> i64 {
        let position = Vector2::new(x, y);
        let scale = Vector2::new(if flip { -scale } else { scale }, -scale);
        for curve in self.lines.values_mut() {
            curve.line.set_position(position);
            curve.line.set_width(LINE_WIDTH);
            curve.line.set_scale(scale);
            curve.line.set_joint_mode(LINE_JOINT_MODE);
        }
        self.lines.len() as i64
    }

    /// Linux 0x4992b0。彗星头和线条使用同一份颜色。
    pub(crate) fn update_function_fade(&mut self, id: i32, alpha: f64) -> Option<f64> {
        let curve = self.lines.get_mut(&id)?;
        curve.color.a = alpha as f32;
        curve.line.set_default_color(curve.color);
        Some(f64::from(curve.color.a))
    }

    /// Linux 0x4b6bd8 → 0x4993c0。在棋盘的 draw 回调中沿用其 CanvasItem 变换。
    pub(crate) fn draw(&self, plane: &mut Control) {
        for curve in self.lines.values() {
            let count = curve.line.get_point_count();
            for (index, radius) in function_drawer::comet_head_samples(count as usize) {
                let pos = curve.line.get_point_position(index as i32);
                plane.draw_circle_ex(pos, radius, curve.color)
                    .filled(function_drawer::COMET_FILLED)
                    .width(function_drawer::COMET_WIDTH)
                    .antialiased(function_drawer::COMET_ANTIALIASED)
                    .done();
            }
        }
    }

    /// Linux 0x4bdfaa..0x4be000。在 GraphwarPlane::clear_state 内联执行。
    pub(crate) fn clear_functions(&mut self) {
        for curve in self.lines.values_mut() {
            curve.line.queue_free();
        }
        self.lines.clear();
    }

    pub(crate) fn line(&self, id: i32) -> Option<&Gd<Line2D>> {
        self.lines.get(&id).map(|curve| &curve.line)
    }

    pub(crate) fn written(&self, id: i32) -> Option<usize> {
        self.lines.get(&id).map(|curve| curve.written)
    }

    pub(crate) fn alpha(&self, id: i32) -> Option<f32> {
        self.lines.get(&id).map(|curve| curve.color.a)
    }

    pub(crate) fn line_count(&self) -> usize {
        self.lines.len()
    }
}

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
pub use live::*;
