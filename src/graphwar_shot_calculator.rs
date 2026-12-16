//! 函数修正、曲线采样与多条路径的结算。
//! Linux 0x3c2530、0x3c2bc0、0x3c5c50、0x3c5f70。见 docs/04 和 docs/05。

use crate::graphwar_mode_manager::FunctionMode;
use crate::math_function::{eval, MathFunction};
#[cfg(test)]
use crate::Function;
use crate::{
    Token, STEP_DEFAULT, LENGTH_TOL, MAX_ABS_X, MAX_ABS_Y, MAX_BISECT_STEPS, TOTAL_LEN,
};

#[doc(hidden)]
pub use crate::_scaffold::shot_settle as settle;

/// 修正常数 `c = y0 - f(±x0)`；实际射击使用 `f(x) + c`。
pub fn correction(tokens: &[Token], x0: f64, y0: f64, flip: bool) -> f64 {
    y0 - eval(tokens, if flip { -x0 } else { x0 }, 0.0, 0.0)
}

/// 右下角那行字：`" + 0.591"` / `" - 1.000"` / `" + NaN"`（3 位小数）。
pub fn correction_text(tokens: &[Token], x0: f64, y0: f64, flip: bool) -> String {
    format_offset(correction(tokens, x0, y0, flip))
}

fn format_offset(c: f64) -> String {
    // 0x3c6043 的无序比较和 -0.0 均走加号。先格式化数字，再扩充 3 字节前缀。
    let (prefix, value) = if c < 0.0 { (" - ", -c) } else { (" + ", c) };
    let digits = format!("{value:.3}");
    let mut out = prefix.to_owned();
    out.push_str(&digits);
    out
}

/// 把 `f(x)+c` 表示成前缀 token 列表。
pub fn shifted_tokens(tokens: &[Token], c: f64) -> Vec<Token> {
    let mut function = MathFunction::from_tokens(tokens.to_vec());
    function.add_offset(c);
    function.into_tokens()
}

/// 端到端：一次射击产生的点序列。
pub fn shot_points(
    text: &str,
    x0: f64,
    y0: f64,
    step: f64,
    flip: bool,
    mode: FunctionMode,
    apply_correction: bool,
) -> Vec<(f64, f64)> {
    let mut function = MathFunction::new(text.to_owned());
    // 0x3c2530 对空 token 也采样。实战普通模式先在 0x470eb0 中写入
    // 带偏移量的文本，微分方程模式将空输入当作零导数。见 room_cycle_truth。
    if apply_correction && mode == FunctionMode::NormalFunction {
        let c = GraphwarShotCalculator::calculate_function_offset(&function, &[x0, y0], flip);
        function.add_offset(c);
    }
    GraphwarShotCalculator::calculate_function(
        &function,
        flip,
        mode,
        x0,
        y0,
        step,
    )
}

/// 便捷封装：服务端步长 + 普通模式。
pub fn shot_default(text: &str, x0: f64, y0: f64) -> Vec<(f64, f64)> {
    shot_points(
        text,
        x0,
        y0,
        STEP_DEFAULT,
        false,
        FunctionMode::NormalFunction,
        true,
    )
}

// ---------------------------------------------------------------------------
// 开火模拟：把三块已验证的积木拼起来
// ---------------------------------------------------------------------------
//
// 组成：掩膜（创建 + 光栅化障碍）→ 点序列（采点）→ 逐点查掩膜。
//
// 以下 simulate 是离线单发辅助入口。原版多发结算 0x3c2bc0 的同名实现
// 在本文件下方的 calculate_shot_results，逐点交错、位置扫描和延迟执行见 docs/05。

use crate::plane::{empty_mask, is_occupied, rasterize, CANVAS_H, CANVAS_W};

/// 障碍物：游戏坐标中心 + 半径（单位与 `size` 相同）。
#[derive(Debug, Clone, Copy)]
pub struct Obstacle {
    pub x: f64,
    pub y: f64,
    pub size: f64,
}

/// 开火模拟结果。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ShotOutcome {
    /// 命中的点序号（`0` = 起点）；未命中为 `None`。
    pub hit_index: Option<usize>,
    /// 点序列长度。
    pub point_count: usize,
}

/// 跑一次模拟：先按障碍建掩膜，再沿点序列逐点查。
///
/// 起点本身通常落在开火士兵身上；这里**不**做"忽略起点"的特殊处理——
/// 掩膜里只有调用方给的障碍，所以起点是否命中取决于障碍怎么给。
pub fn simulate(
    text: &str,
    x0: f64,
    y0: f64,
    step: f64,
    flip: bool,
    mode: FunctionMode,
    obstacles: &[Obstacle],
) -> ShotOutcome {
    let mut mask = empty_mask();
    for ob in obstacles {
        rasterize(&mut mask, ob.x, ob.y, ob.size, 0x00);
    }
    let pts = shot_points(text, x0, y0, step, flip, mode, true);
    let hit_index = pts.iter().position(|&(x, y)| is_occupied(&mask, x, y));
    ShotOutcome { hit_index, point_count: pts.len() }
}

/// 掩膜尺寸，供外部校验缓冲区。
pub const MASK_BYTES: usize = CANVAS_W as usize * CANVAS_H as usize;

#[cfg(test)]
mod tests {
    use super::*;

    // -----------------------------------------------------------------------
    // 真值来源（本模块三条 shot 测试共用）
    // -----------------------------------------------------------------------
    //
    // **逐位**：`unicorn` 直调真二进制三个函数串起来 ——
    //   ① 求值器 `0x4eb9d0` 算修正常数 `c = y0 - f(x0)`；
    //   ② 采样器 `0x3c2530` 出整条点数组（`edx=flip`、`ecx=mode`）；
    //   ③ 光栅化 `0x3f11e0` 出真掩膜、单点碰撞 `0x3f15b0` 逐点查。
    // 复算：`.reference/venv/bin/python tools/gen_test_expectations.py`
    //   → `fixtures/test_expectation_truth.tsv` 的 `shot/B01..B03` 段。
    // ⚠️ 只有**组合方式**（把三个原语按"建掩膜→沿点查"拼起来）是我方推断，
    //    二进制里没找到对应的开火循环（见本文件 §"拼装方式"的说明）。

    /// `sin(x)` + 修正、从 (5,2)、step=0.01、不反向：真二进制给 **2471** 点，
    /// 末点 = `(4038ff851eb85168, 40069903c94a8282)`；整条点数组 FNV 另记在夹具表里。
    #[test]
    fn no_obstacles_means_no_hit() {
        let r = simulate("sin(x)", 5.0, 2.0, 0.01, false, FunctionMode::NormalFunction, &[]);
        assert_eq!(r.hit_index, None);
        // ★ 改前只有 `point_count > 100`（近乎恒真）；现在钉真二进制的点数
        assert_eq!(r.point_count, 2471, "点数与真采样器 0x3c2530 不一致");
        // 点值也钉住（真采样器逐位输出）
        let pts = shot_points("sin(x)", 5.0, 2.0, 0.01, false, FunctionMode::NormalFunction, true);
        let b = |v: f64| v.to_bits();
        assert_eq!(pts.len(), 2471);
        assert_eq!((b(pts[0].0), b(pts[0].1)), (0x4014_0000_0000_0000, 0x4000_0000_0000_0000));
        assert_eq!((b(pts[1].0), b(pts[1].1)), (0x4014_08f5_c28f_5c29, 0x4000_0528_8903_d7b2));
        assert_eq!((b(pts[100].0), b(pts[100].1)), (0x4017_4000_0000_0012, 0x4004_0b1d_5cb3_4366));
        assert_eq!((b(pts[300].0), b(pts[300].1)), (0x401d_6000_0000_004b, 0x400e_a706_aa23_0e22));
        assert_eq!((b(pts[2470].0), b(pts[2470].1)), (0x4038_ff85_1eb8_5168, 0x4006_9903_c94a_8282));
    }

    /// 曲线上放障碍 ⇒ 命中。
    ///
    /// 真值（`unicorn`）：`c` 位 = `4007abe07d78264d`；障碍中心 `ob.y` 位 = `400f961525825a2c`；
    /// 真掩膜 + 真点数组 + 真单点碰撞 ⇒ **首个命中点序号 341**，
    /// 该点坐标 = `(401ed5c28f5c2946, 400f965100411e3c)`。
    #[test]
    fn obstacle_on_the_curve_is_hit() {
        // sin(x) 在 x=5 附近 y≈-0.959 + 修正 2.9589 ≈ 2.0（起点在曲线上）
        let curve_y = (5.0f64).sin() * 1.0;
        let c = 2.0 - curve_y;
        let ob = Obstacle { x: 8.0, y: (8.0f64).sin() + c, size: 0.3 };
        assert_eq!(ob.y.to_bits(), 0x400f_9615_2582_5a2c, "障碍中心与真求值器不一致");
        let r = simulate(
            "sin(x)", 5.0, 2.0, 0.01, false, FunctionMode::NormalFunction,
            &[ob],
        );
        assert!(r.hit_index.is_some(), "曲线上放了障碍却没命中");
        assert!(r.hit_index.unwrap() > 1, "不应在起点就命中");
        // ★ 改前只有 `is_some()` / `> 1`；现在钉真二进制判出来的序号与坐标
        assert_eq!(r.hit_index, Some(341), "首个命中点序号与真二进制不一致");
        let pts = shot_points("sin(x)", 5.0, 2.0, 0.01, false, FunctionMode::NormalFunction, true);
        assert_eq!(
            (pts[341].0.to_bits(), pts[341].1.to_bits()),
            (0x401e_d5c2_8f5c_2946, 0x400f_9651_0041_1e3c),
            "命中点坐标与真采样器不一致"
        );
    }

    /// 障碍远离曲线 ⇒ 不命中（真二进制：整条 2471 点里一个都不撞）。
    ///
    /// 改前这条只有 `hit_index == None`：**实现退化成"弹道只剩 1 点"时也会绿**
    /// （`AGENTS.md` §0.5 引的那次事故就是这种退化）。现在同时钉点数。
    #[test]
    fn obstacle_away_from_the_curve_is_missed() {
        let r = simulate(
            "sin(x)", 5.0, 2.0, 0.01, false, FunctionMode::NormalFunction,
            &[Obstacle { x: 8.0, y: -12.0, size: 0.3 }],
        );
        assert_eq!(r.hit_index, None, "障碍远离曲线却命中了");
        // ★ 真采样器：这条弹道是 2471 点（不是 1 点、也不是 0 点）
        assert_eq!(r.point_count, 2471, "点数与真采样器 0x3c2530 不一致");
    }

    #[test]
    fn mask_bytes_matches_canvas() {
        use crate::plane::mask_index;
        assert_eq!(MASK_BYTES, 1000 * 600);
        assert_eq!(mask_index(0, 0), 0);
        assert_eq!(mask_index(999, 599), 1000 * 600 - 1);
    }
}

/// 与游戏一致的"修正后函数"文本：`原函数` + **带符号**的修正常数（三位小数）。
///
/// 依据是真实抓包（`docs/24` §6.2；`docs/127` §2 的原始字节流帧号）：
///
/// ```text
/// {"FunctionInfo":{"owner_id":234,"function":"0.00","corrected_function":"0.00 + 4.638"}}
/// {"FunctionInfo":{"owner_id":231,"function":"","corrected_function":" + 10.990"}}
/// {"FunctionInfo":{"owner_id":231,"function":"","corrected_function":" - 3.686"}}             ← 帧 182（c < 0）
/// {"FunctionInfo":{"owner_id":233,"function":"abs((abs((-0.57+x))+-4.85))",
///                  "corrected_function":"abs((abs((-0.57+x))+-4.85)) - 11.416"}}               ← 帧 203（c < 0）
/// ```
///
/// ⇒ **运算符本身带符号**：`c >= 0` 写 `" + "`、`c < 0` 写 `" - "`，
/// 而**不是** `" + -3.686"`。这与右下角那行字（[`correction_text`]）是同一个格式，
/// 所以直接复用，不另写一套。
///
/// ⚠️ 2026-11 之前这里是写死的 `format!("{} + {:.3}", …)`：`c < 0` 时会发出
/// `" + -3.686"`，真机从没这么写过（`docs/127` §5 第 1 条、§2.1 第 3 条）。
pub fn corrected_text(text: &str, x0: f64, y0: f64, flip: bool) -> String {
    GraphwarShotCalculator::calculate_corrected_function(text, &[x0, y0], flip)
}

// ---------------------------------------------------------------------------
// 原版 `GraphwarShotCalculator` 的三条关联函数（**真名**，arm64 `.symtab` 原文）
// ---------------------------------------------------------------------------
//
// 这是 T108（`docs/06-verification.md` (6-156)）把「527 分母之外真缺」的 3 条落成源码级函数边界的产物。
// 判据/输入集 = 预注册件 `fixtures/denom_drawers_math_plan.txt`；逐条台账 =
// `fixtures/denom_drawers_math_anchors.tsv`。
//
// | 原版函数 | Android 2.0.60 arm64 `.symtab`（未 strip） | Linux x86-64 `.eh_frame`（`addr_probe fde` 现取） |
// |---|---|---|
// | `calculate_function` | `0x3b5374`, 1020 B | `0x3c2530`..`0x3c2bb9`（0x689） |
// | `calculate_corrected_function` | `0x3b79a8`, 712 B | `0x3c5c50`..`0x3c5f68`（0x318） |
// | `calculate_function_offset_str` | `0x3b7c70`, 744 B | `0x3c5f70`..`0x3c62a7`（0x337） |
//
// 跨构建配对的三条独立链（**观测**，判据见预注册 §2.1）：
//  1. **相邻性**：Android `0x3b5374 + 1020 = 0x3b5770` = `calculate_shot_results` 的起始；
//     Linux `0x3c2530 + 0x689` 补齐到 `0x3c2bc0` = `calculate_shot_results`（T81 隔离对拍用过）。
//     `calculate_corrected_function` 后面紧接 `calculate_function_offset_str`，两份构建都严丝合缝。
//  2. **值级对拍**：三条在 unicorn 下跑 Linux **真机器码**，输出与本文实现逐位/逐字节相同
//     （`fixtures/denom_drawers_math_truth.tsv`；复算 `tools/denom_drawers_truth.py`）。
//  3. `panic::Location` 对本批**用不上**：三条体内 gameLOC = 0（T105 观测）—— 这正是它们落在
//     527 分母**之外**的原因，**不是**"它们不存在"。
//
// ABI（观测）三个输出都经 sret 返回。输入寄存器与调用点可由工具直接复查。
// 关联函数签名和起点的 Rust 类型为推断，无法仅凭 sret 判定是否有 self。
//   `calculate_function`:            rdi=sret(Vec<Vec2>), rsi=&MathFunction（24 B）, edx=flip, ecx=mode,
//                                    xmm0/1/2 = x0, y0, step
//   `calculate_corrected_function`:   rdi=sret(String), rsi=文本指针, rdx=文本长度,
//                                    rcx=起点地址（读取两个 f64，原类型推断）, r8b=flip
//   `calculate_function_offset_str`:  同上
//

/// 0x3c25bd..0x3c25f1。预算只计新点，保留浮点到整数的饱和语义。
pub fn point_budget(step: f64) -> i32 {
    ((TOTAL_LEN / step) as i32).max(1)
}

pub struct GraphwarShotCalculator;

impl GraphwarShotCalculator {
    /// Windows RVA 0x120410。Linux 0x3c6003..0x3c6035 内联了相同的过程。
    /// 仅对起点的 x 取反，代入的 y 和 dy 都是正零。
    pub fn calculate_function_offset(function: &MathFunction, start: &[f64; 2], flip: bool) -> f64 {
        let x = if flip { -start[0] } else { start[0] };
        start[1] - function.evaluate(x, 0.0, 0.0)
    }

    /// `GraphwarShotCalculator::calculate_function`（Linux **`0x3c2530`** / arm64 `0x3b5374`）
    ///
    /// 0x3c255d..0x3c259b 从空 Vec 推入首点。空指针占位值是 8，首次扩容为 4 个点。
    /// 0x3c25f5 按模式分支。每个新点最多试 100 次，步长是目标弦长。
    /// 0x3c25a4 只反转计算中的 x，写回时恢复。两平台的调用点见 tools/sampler_oracle.py。
    pub fn calculate_function(
        function: &MathFunction,
        flip: bool,
        mode: FunctionMode,
        x0: f64,
        y0: f64,
        step: f64,
    ) -> Vec<(f64, f64)> {
        use crate::math_function::hypot;
        let evaluate = |x, y| {
            #[cfg(test)]
            crate::_scaffold::sampler::truth::record(x, y, 0.0);
            function.evaluate(x, y, 0.0)
        };
        let mut points = Vec::new();
        points.push((x0, y0));
        let mut x = if flip { -x0 } else { x0 };
        let mut y = y0;
        'next: for _ in 0..point_budget(step) {
            // Linux 0x3c262f / Android 0x3b5430 在重试循环之外。
            let k1 = if mode == FunctionMode::DiffEqFunction {
                evaluate(x, y)
            } else {
                0.0
            };
            let mut lo = x;
            let mut hi = x + step;
            for _ in 0..MAX_BISECT_STEPS {
                let mid = (lo + hi) * 0.5;
                let h = mid - x;
                let next_y = match mode {
                    FunctionMode::NormalFunction => evaluate(mid, 0.0),
                    FunctionMode::DiffEqFunction => {
                        let half = x + h * 0.5;
                        let k2 = evaluate(half, y + k1 * h * 0.5);
                        let k3 = evaluate(half, y + k2 * h * 0.5);
                        let k4 = evaluate(x + h, y + k3 * h);
                        y + (h / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)
                    }
                };
                let chord = hypot(h, next_y - y);
                if !(LENGTH_TOL > (chord - step).abs()) {
                    if chord > step || chord.is_nan() {
                        hi = mid;
                    } else {
                        lo = mid;
                    }
                    continue;
                }

                if mode == FunctionMode::NormalFunction {
                    // 0x3c2a0a..0x3c2a4d。半步未严格缩短时两端都要重设。
                    let half = (x + mid) * 0.5;
                    let half_y = evaluate(half, 0.0);
                    if !(chord > hypot(half - x, half_y - y)) {
                        lo = x;
                        hi = half;
                        continue;
                    }
                }

                if mid.is_nan()
                    || next_y.is_nan()
                    || mid.abs() > MAX_ABS_X
                    || next_y.abs() > MAX_ABS_Y
                {
                    return points;
                }
                points.push((if flip { -mid } else { mid }, next_y));
                x = mid;
                y = next_y;
                continue 'next;
            }
            break;
        }
        points
    }

    /// `GraphwarShotCalculator::calculate_function_offset_str`（Linux **`0x3c5f70`** / arm64 `0x3b7c70`）
    ///
    /// 右下角那行修正量的文本：`" + 0.591"` / `" - 1.000"` / `" + NaN"` / `" + -0.000"`
    /// （前缀 **3 字节** `" + "` 或 `" - "` + `{:.3}` 格式化的数）。
    ///
    /// 指令锚（x86-64 Linux）：
    ///  * `0x3c5ffd call *[0x9bacf8] -> 0x4ed670` ⇒ 先用 `MathFunction::new` 解析文本
    ///  * `0x3c6003 movsd xmm0,[r14]` + `0x3c600d xorpd xmm0,[0x19e690]` ⇒ `flip` 时 `Point.x` 取反
    ///  * `0x3c602a call 0x4eb9d0` ⇒ 求值器算 `f(±x0)`（`xmm1=y=0`、`xmm2=dy=0`）
    ///  * `0x3c602f movsd xmm1,[r14+8]` + `0x3c6035 subsd xmm1,xmm0` ⇒ **`c = y0 - f(±x0)`**
    ///  * `0x3c6043 ucomisd xmm0,xmm1` + `0x3c6047 jbe 0x3c6100` ⇒ **`0.0 <= c` 走 `+`**
    ///    （NaN 时 `ucomisd` 置 CF=ZF=1，`jbe` 也走 `+` —— 所以 NaN 打印 `" + NaN"`）
    ///  * `0x3c604d andpd xmm1,[0x19c050]` ⇒ 负数分支取绝对值（`0x19c050` = 符号位掩膜 `7fff…ffff`）
    ///  * `0x3c60b8 mov byte [rax+2],0x20` + `0x3c60bc mov word [rax],0x2d20` ⇒ 分配 3 字节前缀
    ///    `" - "`；`+` 分支同形，`word = 0x2b20` = `" + "`
    ///  * `0x3c6125 call *[0x9ba718] -> 0x91ded0` ⇒ `core::fmt`（`{:.3}` 的格式说明在 `.rodata 0x19f3c8`）
    pub fn calculate_function_offset_str(text: &str, start: &[f64; 2], flip: bool) -> String {
        let function = MathFunction::new(text.to_owned());
        format_offset(Self::calculate_function_offset(&function, start, flip))
    }

    /// `GraphwarShotCalculator::calculate_corrected_function`（Linux **`0x3c5c50`** / arm64 `0x3b79a8`）
    ///
    /// = 原文**逐字** + 把原文里**未闭合的 `(`** 用 `)` 补齐 + 修正常数文本。
    ///
    /// 指令锚（x86-64 Linux）：
    ///  * `0x3c5c5e mov r15,rcx` / `0x3c5c61 mov r14,rdx` / `0x3c5c64 mov r12,rsi`
    ///    ⇒ 入参 = (sret, 文本指针, 文本长度, `&Point`, flip)
    ///  * `0x3c5c80 inc ebp`（遇 `(` 加深）/ `0x3c5d20 cmp edx,0x29` + `0x3c5d2b test ebp,ebp`
    ///    + `0x3c5d2d setg dl` + `0x3c5d30 sub ebp,edx` ⇒ 遇 `)` **只在计数 >0 时减**，
    ///    所以净未闭合数**永不为负**（多余的 `)` 原样留着，前面不会补 `(`）
    ///  * `0x3c5e1c`..`0x3c5e58` 把原文字节复制进新 `String`
    ///  * `0x3c5e90` 循环 `0x3c5e97 mov byte ptr [r13+rsi],0x29` ⇒ 每个未闭合的 `(` 补一个 `')'`
    ///  * `0x3c5d9a call *[0x9bacf0] -> 0x3c5f70` ⇒ 修正常数文本仍按**原文**算
    ///    （`rsi/r12`、`rdx/r14` 全程没被改写）
    ///  * `0x3c5dd8` 把 offset 串 `memcpy` 接到补齐后的文本后面
    ///
    /// ⚠️ 2026-11-28 之前我方（[`corrected_text`]）只做 `format!("{}{}", text, offset)`
    /// —— **不会补括号**。真二进制会（本轮值级对拍 `fixtures/denom_drawers_math_truth.tsv`
    /// 的 `V3-01..V3-07`：`"(x" -> "(x) + 1.000"`、`"(()" -> "(()) + 2.000"`、`"x)" -> "x) …"`）。
    /// 这是本轮修掉的一处**真实差异**（不是实现风格）。
    pub fn calculate_corrected_function(text: &str, start: &[f64; 2], flip: bool) -> String {
        let mut depth = 0i32;
        for ch in text.chars() {
            match ch {
                '(' => depth = depth.wrapping_add(1),
                ')' if depth > 0 => depth -= 1,
                _ => {}
            }
        }
        // 0x3c5e3d..0x3c5eef 按原文长度分配，补括号和追加偏移会分别触发扩容。
        let mut out = text.to_owned();
        for _ in 0..depth {
            out.push(')');
        }
        out.push_str(&Self::calculate_function_offset_str(text, start, flip));
        out
    }
}

#[cfg(test)]
mod correction_tests {
    use super::*;

    /// 真实抓包样本：士兵 234 用 `0.00` 开火，修正文本是 `0.00 + 4.638`。
    #[test]
    fn correction_matches_captured_text_234() {
        let x0 = 1.651220991201045_f64;
        let y0 = 4.638020825690482_f64;
        let txt = corrected_text("0.00", x0, y0, false);
        assert_eq!(txt, "0.00 + 4.638", "抓包里的修正文本");
    }

    /// 真实抓包样本：士兵 231 用空函数开火，修正文本是 ` + 10.990`。
    #[test]
    fn correction_matches_captured_text_231() {
        let x0 = -19.512760846799154_f64;
        let y0 = 10.99018276610812_f64;
        let txt = corrected_text("", x0, y0, false);
        assert_eq!(txt, " + 10.990", "抓包里的修正文本");
    }

    /// **符号**的回归：`c < 0` 时运算符是 `" - "`，不是 `" + -"`。
    ///
    /// 三条都是原始字节流抓包的**原文**（`docs/127` §2；`start_x/start_y` 取自同一回合的
    /// `FunctionPoints`）。旧实现（写死 `" + "`）在 182/203 这两条上会给出
    /// `" + -3.686"` / `" + -11.416"`，真机从没这么写过。
    #[test]
    fn correction_operator_carries_the_sign_of_the_constant() {
        // 帧 182/183：士兵 231（Team1 ⇒ flip=false）空函数 ⇒ c = y0 = -3.6861
        assert_eq!(
            corrected_text("", -13.429861913415694, -3.686102115928783, false),
            " - 3.686",
            "抓包帧 182"
        );
        // 帧 203/204：士兵 233（Team2 ⇒ flip=true）曲线 + 负常数
        assert_eq!(
            corrected_text("abs((abs((-0.57+x))+-4.85))", 14.305645069934501, -1.3905063945238432, true),
            "abs((abs((-0.57+x))+-4.85)) - 11.416",
            "抓包帧 203"
        );
        // 帧 143/144：士兵 230 空函数，同一条链上的另一个负样本
        assert_eq!(
            corrected_text("", -8.2808732224322, -3.4200779499591807, false),
            " - 3.420",
            "抓包帧 143"
        );
        // 正号那一侧照旧（帧 161/162，flip=true）
        assert_eq!(
            corrected_text("cos((0.19*(6.70+x)))", 11.962551145879328, 3.7443842094294837, true),
            "cos((0.19*(6.70+x))) + 3.204",
            "抓包帧 161"
        );
    }

    /// NaN 仍走 `+` 那一侧（`correction_text` 的既有行为，别被上面的符号分支带跑）。
    #[test]
    fn correction_keeps_the_nan_branch() {
        assert_eq!(corrected_text("0.00", 0.0, f64::NAN, false), "0.00 + NaN");
        assert_eq!(corrected_text("", 0.0, f64::NAN, false), " + NaN");
        // 正/负两侧的定值（c = 2.000 / -2.000）
        assert_eq!(corrected_text("0.00", 1.0, 2.0, false), "0.00 + 2.000");
        assert_eq!(corrected_text("0.00", 1.0, -2.0, false), "0.00 - 2.000");
    }

    /// 抓到的弹道终点必须落在我们算出的轨迹上（这两发都是水平直线）。
    #[test]
    fn captured_shot_endpoints_lie_on_our_trajectory() {
        // (起点 x, 起点 y, 抓到的终点 x, 终点 y, 是否反向)
        // 方向由实测确定：第一发向左（flip=true），第二发向右（flip=false）
        let cases = [
            (1.651220991201045_f64, 4.638020825690482_f64, -16.405029008797804_f64, 4.638_f64, true),
            (-19.512760846799154_f64, 10.99018276610812_f64, -12.040885846800286_f64, 10.99_f64, false),
        ];
        for (x0, y0, end_x, end_y, flip) in cases {
            let pts = shot_points("0.00", x0, y0, crate::SERVER_STEP, flip, FunctionMode::NormalFunction, true);
            assert!(!pts.is_empty());
            // 水平直线：整条轨迹 y 恒等于修正后的常数
            let c = y0; // f(x)=0 ⇒ 修正后恒为 y0
            assert!((pts[0].1 - c).abs() < 1e-9, "起点 y 不符");
            assert!(pts.iter().all(|p| (p.1 - c).abs() < 1e-9), "应恒为水平线");
            // 抓到的爆炸点 y 与轨迹一致（抓到的是三位小数）
            assert!((pts[0].1 - end_y).abs() < 5e-4, "终点 y 与轨迹不符: {} vs {}", pts[0].1, end_y);
            // 终点 x 必须落在轨迹覆盖的 x 区间内
            let (mut lo, mut hi) = (f64::INFINITY, f64::NEG_INFINITY);
            for p in &pts {
                lo = lo.min(p.0);
                hi = hi.max(p.0);
            }
            assert!(end_x >= lo - 1e-6 && end_x <= hi + 1e-6,
                    "终点 x={end_x} 不在轨迹 x 区间 [{lo}, {hi}] 内");
        }
    }
}

#[cfg(test)]
mod denom_truth_tests {
    //! T108：`fixtures/denom_drawers_math_truth.tsv` 的**值级对拍**。
    //!
    //! 真值来源：Linux x86-64 `libgraphwarrust.so` 的**真机器码**在 unicorn 下直跑
    //! （`tools/crossarch_emu.py::X86` → `.reference/analysis-repo/analysis/gwemu.py`，
    //! 真 glibc libm）—— **不是**本实现的输出，也不是 `cargo test` 自证。
    //! 生成/复算：`.reference/venv/bin/python tools/denom_drawers_truth.py`（`--check` 只比对）。
    //!
    //! 覆盖（预注册 `fixtures/denom_drawers_math_plan.txt` §3）：
    //!  * `S1` = `calculate_function`（`0x3c2530`）20 组：点数 + 整条点数组 FNV + 首/末点逐位；
    //!  * `S2S3` = `calculate_corrected_function`（`0x3c5c50`）+ `calculate_function_offset_str`
    //!    （`0x3c5f70`）33 组：两条返回的 `String` **逐字节**（长度 + 内容）相同；
    //!  * `S2S3-extra` = 本轮读反汇编后**新发现**的行为（未闭合 `(` 补 `)`；`-0.0`/`±inf` 边界）
    //!    11 组，标注为"不在预注册输入集内"。
    use super::*;

    const TRUTH: &str = include_str!("../re/fixtures/denom_drawers_math_truth.tsv");

    // ---------------------------------------------------------------- TSV 读
    fn table() -> (Vec<&'static str>, Vec<Vec<&'static str>>) {
        let mut cols: Vec<&'static str> = Vec::new();
        let mut rows: Vec<Vec<&'static str>> = Vec::new();
        for line in TRUTH.lines() {
            let line = line.trim_end_matches('\r');
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let f: Vec<&'static str> = line.split('\t').collect();
            if cols.is_empty() {
                cols = f;
            } else {
                rows.push(f);
            }
        }
        assert!(!cols.is_empty(), "真值表没有表头 —— 夹具坏了");
        (cols, rows)
    }

    fn col(cols: &[&'static str], name: &str) -> usize {
        cols.iter()
            .position(|c| *c == name)
            .unwrap_or_else(|| panic!("真值表缺列 {name}"))
    }

    fn get<'a>(row: &[&'a str], i: usize) -> &'a str {
        row.get(i).copied().unwrap_or("")
    }

    // ---------------------------------------------------------------- 工具
    fn bits(h: &str) -> f64 {
        f64::from_bits(u64::from_str_radix(h.trim(), 16).expect("f64 位模式"))
    }

    fn fnv1a64(bytes: &[u8]) -> u64 {
        let mut h: u64 = 0xCBF2_9CE4_8422_2325;
        for b in bytes {
            h = (h ^ (*b as u64)).wrapping_mul(0x100_0000_01B3);
        }
        h
    }

    fn points_bytes(pts: &[(f64, f64)]) -> Vec<u8> {
        let mut v = Vec::with_capacity(pts.len() * 16);
        for (x, y) in pts {
            v.extend_from_slice(&x.to_le_bytes());
            v.extend_from_slice(&y.to_le_bytes());
        }
        v
    }

    fn hex_encode(b: &[u8]) -> String {
        b.iter().map(|x| format!("{x:02x}")).collect()
    }

    fn hex_decode(s: &str) -> Vec<u8> {
        let s = s.trim();
        assert!(s.len() % 2 == 0, "十六进制长度不是偶数: {s:?}");
        (0..s.len())
            .step_by(2)
            .map(|i| u8::from_str_radix(&s[i..i + 2], 16).expect("hex"))
            .collect()
    }

    /// token tag -> `Function`（原程序 tag 编号，见 `src/lib.rs::Function` 的 `repr(u64)`）。
    fn tag_fn(t: u64) -> Function {
        match t {
            0 => Function::VarX,
            1 => Function::VarY,
            2 => Function::VarDy,
            3 => Function::Add,
            4 => Function::Sub,
            5 => Function::UnaryMinus,
            6 => Function::Mul,
            7 => Function::Divide,
            8 => Function::Pow,
            9 => Function::Sqrt,
            10 => Function::Log,
            11 => Function::Ln,
            12 => Function::Exp,
            13 => Function::Abs,
            14 => Function::Sin,
            15 => Function::Cos,
            16 => Function::Tan,
            17 => Function::Const,
            18 => Function::LeftBracket,
            19 => Function::RightBracket,
            other => panic!("未知 token tag {other}"),
        }
    }

    /// `tag:valuebits;...` -> token 列表（空串 = 空 token 流）。
    fn parse_tokens(field: &str) -> Vec<Token> {
        if field.is_empty() {
            return Vec::new();
        }
        field
            .split(';')
            .map(|t| {
                let (tag, val) = t.split_once(':').expect("tag:value");
                Token::from_parts(tag_fn(u64::from_str_radix(tag, 10).expect("tag")), bits(val))
            })
            .collect()
    }

    // ---------------------------------------------------------------- ① 采样器
    /// `calculate_function`（`0x3c2530`）20 组值级对拍。
    ///
    /// 空 token 也进入求值器。初始 y 为 0 时 V1-06/07/08 与常量 0 的 V1-01 同轨。
    #[test]
    fn calculate_function_matches_real_machine_code() {
        let (cols, rows) = table();
        let c_sec = col(&cols, "section");
        let c_case = col(&cols, "case");
        let t_tok = col(&cols, "tokens");
        let t_x = col(&cols, "x");
        let t_y = col(&cols, "y");
        let t_step = col(&cols, "step");
        let t_flip = col(&cols, "flip");
        let t_mode = col(&cols, "mode");
        let t_n = col(&cols, "n");
        let t_fnv = col(&cols, "fnv");
        let t_first = col(&cols, "first");
        let t_last = col(&cols, "last");

        let mut checked = 0;
        for row in &rows {
            if get(row, c_sec) != "S1" {
                continue;
            }
            let case = get(row, c_case);
            let toks = parse_tokens(get(row, t_tok));
            let mode = if get(row, t_mode) == "1" { FunctionMode::DiffEqFunction } else { FunctionMode::NormalFunction };
            let flip = get(row, t_flip) != "0";
            let pts = GraphwarShotCalculator::calculate_function(
                &crate::math_function::MathFunction::from_tokens(toks),
                flip,
                mode,
                bits(get(row, t_x)),
                bits(get(row, t_y)),
                bits(get(row, t_step)),
            );
            let want_n: usize = get(row, t_n).parse().expect("n");
            assert_eq!(pts.len(), want_n, "{case}: 点数与真采样器 0x3c2530 不一致");
            let want_fnv = u64::from_str_radix(get(row, t_fnv), 16).expect("fnv");
            assert_eq!(
                fnv1a64(&points_bytes(&pts)),
                want_fnv,
                "{case}: 整条点数组与真机器码不一致（逐位判据）"
            );
            if want_n > 0 {
                let pt = |field: &str| -> (f64, f64) {
                    let (a, b) = field.split_once(',').expect("x,y");
                    (bits(a), bits(b))
                };
                let (fx, fy) = pt(get(row, t_first));
                assert_eq!(
                    (pts[0].0.to_bits(), pts[0].1.to_bits()),
                    (fx.to_bits(), fy.to_bits()),
                    "{case}: 首点与真机器码不一致"
                );
                let (lx, ly) = pt(get(row, t_last));
                assert_eq!(
                    (pts[pts.len() - 1].0.to_bits(), pts[pts.len() - 1].1.to_bits()),
                    (lx.to_bits(), ly.to_bits()),
                    "{case}: 末点与真机器码不一致"
                );
            }
            checked += 1;
        }
        assert_eq!(checked, 20, "S1 真值行数变了（预注册 §3.1 是 20 组）");
    }

    // ---------------------------------------------------------------- ② 修正量外壳
    /// `calculate_corrected_function`（`0x3c5c50`）+ `calculate_function_offset_str`
    /// （`0x3c5f70`）44 组的**逐字节**对拍（`S2S3` 33 + `S2S3-extra` 11）。
    #[test]
    fn corrected_function_matches_real_machine_code() {
        let (cols, rows) = table();
        let c_sec = col(&cols, "section");
        let c_case = col(&cols, "case");
        let t_text = col(&cols, "texts");
        let t_x = col(&cols, "x");
        let t_y = col(&cols, "y");
        let t_flag = col(&cols, "flag");
        let t_clen = col(&cols, "corr_len");
        let t_chex = col(&cols, "corr_hex");
        let t_olen = col(&cols, "off_len");
        let t_ohex = col(&cols, "off_hex");

        let (mut n_main, mut n_extra) = (0, 0);
        for row in &rows {
            let sec = get(row, c_sec);
            if sec != "S2S3" && sec != "S2S3-extra" {
                continue;
            }
            let case = get(row, c_case);
            let text = String::from_utf8(hex_decode(get(row, t_text))).expect("UTF-8");
            let x0 = bits(get(row, t_x));
            let y0 = bits(get(row, t_y));
            // 第 4 参在真二进制里按 **bool** 解释（`r8b`；`flag=0x100` 的低字节是 0 ⇒ 不 flip，
            // 见 V2-14/V2-15）—— 不是 mode。
            let flip = (get(row, t_flag).parse::<u32>().expect("flag") & 0xff) != 0;

            let corr = GraphwarShotCalculator::calculate_corrected_function(&text, &[x0, y0], flip);
            let off = GraphwarShotCalculator::calculate_function_offset_str(&text, &[x0, y0], flip);

            assert_eq!(
                corr.as_bytes().len(),
                get(row, t_clen).parse::<usize>().expect("corr_len"),
                "{case}: corrected 文本长度与真二进制不一致"
            );
            assert_eq!(
                hex_encode(corr.as_bytes()),
                get(row, t_chex),
                "{case}: corrected 文本逐字节与真二进制不一致（{:?}）",
                corr
            );
            assert_eq!(
                off.as_bytes().len(),
                get(row, t_olen).parse::<usize>().expect("off_len"),
                "{case}: offset 文本长度与真二进制不一致"
            );
            assert_eq!(
                hex_encode(off.as_bytes()),
                get(row, t_ohex),
                "{case}: offset 文本逐字节与真二进制不一致（{:?}）",
                off
            );
            if sec == "S2S3" {
                n_main += 1;
            } else {
                n_extra += 1;
            }
        }
        assert_eq!(n_main, 33, "S2S3 真值行数变了（预注册 §3.2 是 33 组）");
        assert_eq!(n_extra, 11, "S2S3-extra 行数变了（本轮追加 11 组）");
    }

    /// 可读版：真二进制给的三条关键行为（值取自 `fixtures/denom_drawers_math_truth.tsv`）。
    #[test]
    fn corrected_function_quirks_from_real_binary() {
        // ① 原文**逐字**保留（大写/空格都不规范化）：`X^3`, `x ^ 3`, `x^3   `（V2-08/07/09）
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("X^3", &[1.0, 0.0], false),
            "X^3 - 1.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("x ^ 3", &[1.0, 0.0], false),
            "x ^ 3 - 1.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("x^3   ", &[1.0, 0.0], false),
            "x^3    - 1.000"
        );
        // ② 未闭合的 `(` 会被补 `)`，多余的 `)` 原样留着（V3-01/02/03/05/06/07）
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("(x", &[1.0, 2.0], false),
            "(x) + 1.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("((x", &[1.0, 2.0], false),
            "((x)) + 1.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("x)", &[1.0, 2.0], false),
            "x) + 1.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("(()", &[1.0, 2.0], false),
            "(()) + 2.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("x(", &[1.0, 2.0], false),
            "x() + 2.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("))x((", &[1.0, 2.0], false),
            "))x(()) + 2.000"
        );
        // ③ 边界：`c = -0.0` 走 `+` 分支但把 `-0.0` 原样格式化（V3-08）；
        //    `±inf` 打印 `inf`（V3-09/10）；NaN 走 `+`（V2-21）
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("0", &[1.0, -0.0], false),
            " + -0.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("x", &[1e308, -1e308], false),
            " - inf"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("x", &[-1e308, 1e308], false),
            " + inf"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("sqrt(-1)", &[1.0, 0.0], false),
            " + NaN"
        );
        // ④ 第 4 参是 **bool**，不是 mode：低字节 0 的 0x100 ⇒ 不反向（V2-14 真值是 `+ 2.402`）
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("sin(x)", &[2.5, 3.0], false),
            " + 2.402"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("sin(x)", &[2.5, 3.0], true),
            " + 3.598"
        );
        // ⑤ 旧 API 也跟着修好了（之前只 `format!("{}{}")`，不补括号）
        assert_eq!(corrected_text("(x", 1.0, 2.0, false), "(x) + 1.000");
    }
}

// ---------------------------------------------------------------------------
// 原版 `GraphwarShotCalculator::calculate_shot_results`（Linux `0x3c2bc0`）
// ---------------------------------------------------------------------------
//
// 旧分段图见 fixtures/f3_heavy2_segments.tsv。指针字段由构造器 0x51eb90
// 的复制顺序和评分器 0x51a750 的调用实参共同确定。
use crate::graphwar_function_manager::GraphwarFunctionData;
use crate::graphwar_life_manager::GraphwarLifeData;
use crate::graphwar_plane_pos_manager::{GraphwarPlanePosData, PosDef};
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamData};
use crate::graphwar_turn_manager::GraphwarTurnData;
use std::collections::HashSet;
use std::sync::{Arc, Mutex};

/// Linux `0x3c2bc0` 的第二参数，64 字节。真开火在 `0x4717ef..0x471825`
/// 开启裁剪和挖洞。评分在 `0x51eb90` 禁止挖洞，裁剪和穿障计数互斥。
#[repr(C)]
#[derive(Debug, Clone, Default)]
pub struct ShotConfig {
    pub step: f64,
    pub mask: Arc<Mutex<Vec<u8>>>,
    pub positions: Arc<Mutex<GraphwarPlanePosData>>,
    pub life: Arc<Mutex<GraphwarLifeData>>,
    pub turn: Arc<Mutex<GraphwarTurnData>>,
    pub functions: Arc<Mutex<GraphwarFunctionData>>,
    pub teams: Arc<Mutex<GraphwarTeamData>>,
    pub rasterize_obstacles: bool,
    pub function_mode: FunctionMode,
    pub enabled: bool,
    pub count_obstacles: bool,
}

/// 0x3c2d5e..0x3c2d89。前三个机器字是 Vec 的容量、指针、长度。
#[derive(Debug)]
#[repr(C)]
struct ShotPath {
    points: Vec<(f64, f64)>,
    owner: u32,
    flip: bool,
}

/// Android 符号给出类型名。Linux 返回的每项均为 32 字节，Vec 容量的
/// 高位空域表示其余四个变体。变体名按消费行为命名，原名未知。
#[derive(Debug, Clone, PartialEq)]
pub enum GraphwarShotResult {
    Path { points: Vec<(f64, f64)>, owner: u32 },
    /// 0x8000…0000。命中掩膜的点也保留在 Path 中。
    Obstacle { x: f64, y: f64, owner: u32, index: u32 },
    /// 0x8000…0001。对同一目标只保留最小下标。
    Hit { target: u32, index: u32 },
    /// 0x8000…0002。距离只在这条分支返回，未扫描到任何点时为 f64::MAX。
    Miss { distance: f64, owner: u32, target: u32 },
    /// 0x8000…0003。全局首次命中下标之前落入障碍的点数。
    Count { owner: u32, count: u32 },
}

/// **S6 的内联像素换算**：棋盘坐标 → 掩膜像素坐标。**逐位**档。
///
/// 真机器码（`0x3c37ee` 起，三对里第一对的 x 那一半）：
///
/// ```text
/// 0x3c37ee  mulsd  xmm0, [0x19d570?]   ; 1000.0
/// 0x3c37f6  divsd  xmm0, [.rodata]     ; 50.0
/// 0x3c37fe  addsd  xmm0, [.rodata]     ; 500.0      （y 那一半是 300.0）
/// 0x3c3808  ucomisd xmm0, xmm0
/// 0x3c380c  mov    eax, 0              ; ← NaN 时保留 0
/// 0x3c3811  jp     0x3c3827
/// 0x3c3813  maxsd xmm0, -2147483648.0  ; ↓ 这两条 + cvttsd2si 就是 **Rust `as i32` 的饱和语义**
/// 0x3c381b  minsd xmm0,  2147483647.0
/// 0x3c3823  cvttsd2si eax, xmm0
/// ```
///
/// ⇒ `col = sat_i32(1000.0 * x / 50.0 + 500.0)`、`row = sat_i32(1000.0 * y / 50.0 + 300.0)`，
/// 与 `src/plane.rs` 的 `px = 20x + 500` / `py = 20y + 300` **同一算式**（只是原版写成了
/// `×1000/50`，`src/plane.rs` 直接写了 `×20`；**逐位**的免责条件见下）。
///
/// ⚠️ **逐位的边界**：`1000.0*x/50.0` 与 `20.0*x` 在 2 的幂缩放意义下不同（前者两次舍入），
/// 所以本函数**照抄三步运算顺序**，不写成 `20.0 * x` —— 否则 1 ulp 就不保证。
#[must_use]
pub fn mask_pixel(x: f64, y: f64) -> (i32, i32) {
    // 三步顺序照抄指令流：`mulsd 1000.0` → `divsd 50.0` → `addsd 500.0|300.0`
    // （**不能**写成 `20.0 * x`：那样只有一次舍入，1 ulp 就不保证）
    let cx = 1000.0 * x / 50.0 + 500.0;
    let cy = 1000.0 * y / 50.0 + 300.0;
    // NaN ⇒ 0（`ucomisd xmm0,xmm0` + `jp` 跳过整个饱和块，eax/ecx 保持先前置的 0）；
    // 其余走 saturating 转换（`maxsd`/`minsd`/`cvttsd2si` 三件套）。
    let col_i = if cx.is_nan() { 0 } else { cx as i32 };
    let row_i = if cy.is_nan() { 0 } else { cy as i32 };
    (col_i, row_i)
}

/// 掩膜槽位：越界（`col > 999` / `row > 599`）返回 `None`。**观测**档。
///
/// 依据：`0x3c3863 cmp eax,0x3e7` + `ja`、`0x3c386a cmp ecx,0x257` + `ja`，
/// 越界直接跳到 `0x3c3898`（= 当作"挡住"或继续别的处理，见 [`mask_allows`]）；
/// 否则 `0x3c3876 imul ecx,ecx,0x3e8` + `0x3c387e add rdi,rcx` ⇒ `idx = row*1000 + col`。
#[must_use]
pub fn mask_slot(x: f64, y: f64) -> Option<usize> {
    let (col, row) = mask_pixel(x, y);
    if !crate::plane::in_canvas(col, row) {
        return None;
    }
    Some(row as usize * 1000 + col as usize)
}

/// 弹道在 `(x, y)` 处能否继续：`true` = 可通行。**观测**档。
///
/// 依据：`0x3c3881 cmp rsi,rdi`（`rsi` = 掩膜长度）+ `jbe 0x3c55e1`（越界 panic）
/// 之后 `0x3c388a mov rax,[rbp+0x20]` + `0x3c388e cmp byte [rax+rdi],0xff` + `je` 继续
/// ⇒ **`0xFF` = 空**；而**像素越界**（`col>999 || row>599`）在 `0x3c3868`/`0x3c3870` 就 `ja` 走了
/// "不继续"那一支 ⇒ **画布外算命中**（与 `0x3f15b0` 的 `is_obstacle` 同义，`docs/08` §11）。
#[must_use]
pub fn mask_allows(mask: &[u8], x: f64, y: f64) -> bool {
    match mask_slot(x, y) {
        None => false,
        Some(i) => mask[i] == 0xff,
    }
}

impl ShotPath {
    /// 0x3c4030..0x3c43e6。二分保留靠近射手的端点，随后只扫到远端边界。
    /// 未命中时这里的最小距离可能大于整条轨迹的最近距离。
    fn probe(&self, target: u32, PosDef { pos_x: x, pos_y: y, radius }: PosDef) -> GraphwarShotResult {
        let (near, far) = if self.flip { (x + radius, x - radius) } else { (x - radius, x + radius) };
        let before = |a, b| if self.flip { a > b } else { a < b };
        let mut lo = 0;
        let mut hi = self.points.len().saturating_sub(1);
        while hi > lo + 1 {
            let mid = (lo + hi) >> 1;
            let px = self.points[mid].0;
            if before(px, near) {
                lo = mid;
            } else if px == near {
                lo = mid;
                break;
            } else {
                hi = mid;
            }
        }
        let mut distance = f64::MAX;
        for (i, &(px, py)) in self.points.iter().enumerate().skip(lo) {
            if before(far, px) {
                break;
            }
            let d = sqrt_sumsq(px - x, py - y);
            if radius > d {
                return GraphwarShotResult::Hit { target, index: i as u32 };
            }
            distance = distance.min(d);
        }
        GraphwarShotResult::Miss { distance, owner: self.owner, target }
    }
}

impl GraphwarShotCalculator {
    /// Linux `0x3c4876..0x3c4bdb`、Android `0x3b6ae0..0x3b6d3c` 内联。
    /// Mac 的两个闭包分别保留了 `sort_by` 和 `Vec::retain` 的调用名。
    /// 只传入目标扫描产生的记录。同下标保留扫描顺序，距离记录不参与去重。
    #[must_use]
    pub fn remove_duplicate_hits(mut contacts: Vec<GraphwarShotResult>) -> Vec<GraphwarShotResult> {
        use std::cmp::Ordering;
        use GraphwarShotResult::Hit;

        contacts.sort_by(|a, b| match (a, b) {
            (Hit { index: i, .. }, Hit { index: j, .. }) => i.cmp(j),
            (Hit { .. }, _) => Ordering::Less,
            (_, Hit { .. }) => Ordering::Greater,
            _ => Ordering::Equal,
        });
        let mut seen = HashSet::new();
        contacts.retain(|event| match event {
            Hit { target, .. } => seen.insert(*target),
            _ => true,
        });
        contacts
    }

    /// Linux `0x3c2bc0`，由实战 `0x471825` 和 AI `0x51a9a1` 共用。
    /// 观测见 `tools/evolutionator_oracle.py`。入表的函数已完成偏移修正。
    pub fn calculate_shot_results(cfg: &ShotConfig) -> Vec<GraphwarShotResult> {
        use GraphwarShotResult::{Count, Hit, Obstacle, Path};

        let active = cfg.turn.lock().unwrap().get_current_turn_soldiers();
        let mode = cfg.function_mode;
        let mut paths = Vec::new();
        for owner in active {
            let Some(function) = cfg.functions.lock().unwrap().get_function(owner) else { continue };
            let Some(PosDef { pos_x: x, pos_y: y, .. }) = cfg.positions.lock().unwrap().get_position(owner) else { continue };
            let Some(team) = cfg.teams.lock().unwrap().get_team(owner) else { continue };
            let flip = team == GraphwarTeam::Team2;
            let points = Self::calculate_function(&function, flip, mode, x, y, cfg.step);
            paths.push(ShotPath { points, owner, flip });
        }

        let mut out = Vec::new();
        // 0x3c34f9..0x3c3c51。按采样下标交错。较早的路径在本轮挖出的洞
        // 会立即改变后续路径的碰撞结果。禁用裁剪仍执行后面的目标检测。
        if cfg.enabled {
            let mut mask = cfg.mask.lock().unwrap();
            let max_len = paths.iter().map(|p| p.points.len()).max().unwrap_or(0);
            for i in 0..max_len {
                for path in &mut paths {
                    let Some(&(x, y)) = path.points.get(i) else { continue };
                    if !mask_allows(&mask, x, y) {
                        out.push(Obstacle { x, y, owner: path.owner, index: i as u32 });
                        path.points.truncate(i + 1);
                        if cfg.rasterize_obstacles {
                            crate::plane::rasterize(&mut mask, x, y, 0.5, 0xff);
                        }
                    }
                }
            }
        }

        // 0x3c3cd0..0x3c4762。每条路径按位置表的桶序检查存活目标。
        let mut contacts = Vec::new();
        for path in &paths {
            let positions = cfg.positions.lock().unwrap();
            let life = cfg.life.lock().unwrap();
            for (&target, &pos) in positions.get_all_positions() {
                if target != path.owner && life.get_alive(target) == Some(true) {
                    contacts.push(path.probe(target, pos));
                }
            }
        }
        out.extend(Self::remove_duplicate_hits(contacts));

        // 0x3c4c80..0x3c50c5。所有路径共用一个截止点，不含命中点本身。
        if cfg.count_obstacles {
            let end = out.iter().filter_map(|event| match event {
                Hit { index, .. } => Some(*index),
                _ => None,
            }).min().unwrap_or(u32::MAX);
            let mask = cfg.mask.lock().unwrap();
            for path in &paths {
                let count = path.points.iter().take(end as usize)
                    .filter(|&&(x, y)| !mask_allows(&mask, x, y)).count() as u32;
                out.push(Count { owner: path.owner, count });
            }
        }
        out.extend(paths.into_iter().map(|p| Path { owner: p.owner, points: p.points }));
        out
    }
}

// ---------------------------------------------------------------------------
// T129（`docs/06-verification.md` (6-176)）：T115 遗留的 6 段 —— **S12/S13 探测** + **S10 的 hash/距离**
// ---------------------------------------------------------------------------
//
// 这一段只落**能值级对拍**的部分（真值 = `fixtures/f3_heavy2_rest_truth.tsv`，
// 生成器 `tools/heavy2_rest_truth.py`，执行体 = 真机器码 + unicorn；正/负对照 `--controls` 全过）。
// 段结构（块图 / 回边 / 早退）见 `fixtures/f3_heavy2_s10_bbmap.tsv` 与 `fixtures/shotsolver_rest_plan.txt`。

/// S12/S13 的 **hashbrown 探测**结果（元素 4 字节 ⇒ `HashSet<u32>` 形态）。**逐位**档。
///
/// 三段真机器码在 unicorn 下逐例对拍（`tests::heavy2_rest` 的 `HB_PROBE_S12`/`HB_PROBE_S13` 行）：
/// 12 例 × 2 个实例 = 24 例，命中下标与"未命中/无空槽"全部逐例相等。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Probe {
    /// 命中：给出**桶下标**（`(pos + bit) & mask`）。
    Hit(usize),
    /// 未命中：探测到**含 EMPTY 控制字节（`0xFF`）的组**为止。
    Miss,
    /// 组内**一个 `0xFF` 都没有** ⇒ 真机器码在这里**永不返回**（本轮实测：指令预算耗尽）。
    /// 真实 hashbrown 保证每张表至少一个 EMPTY，所以这个分支在合法表上不可达；
    /// 它存在只是为了把"这条负结论"写成可测的形态，而不是假装它不存在。
    NoEmptySlot,
}

impl Probe {
    /// 是否命中（对拍夹具里 `out2 = 1` 的编码）。
    pub fn is_hit(self) -> bool {
        matches!(self, Probe::Hit(_))
    }
}

/// **S12 / S13**：hashbrown `RawTable::find` 的探测层，元素 4 字节。**逐位**档。
///
/// ## 逐条依据（真机器码，S12 `0x3c4940..0x3c49ab`；S13 同形）
///
/// | 指令 | 含义 |
/// |---|---|
/// | `and rax,rdx` | `pos = hash & mask`（`h1`） |
/// | `movdqu xmm1,[rcx+rax]` + `pcmpeqb xmm2,xmm0` + `pmovmskb edi,xmm2` | 16 字节控制字节组里**等于 h2** 的位 |
/// | `tzcnt` / `add r9,rax` / `and r9,rdx` / `shl r9,2` | 位下标 → 桶下标 → 元素地址 `ctrl - idx*4` |
/// | `cmp r8d,[r10-4]` | 比 key（元素 4 字节 ⇒ 桶 i 落在 `ctrl-(i+1)*4`） |
/// | `lea r8d,[rdi-1]; and r8w,di` | 清最低置位，继续同组下一个候选 |
/// | `pcmpeqd`+`pcmpeqb`+`pmovmskb` | 组内有没有 `0xFF`（EMPTY）⇒ **只有 `0xFF` 是"停"的记号**（`0x80` DELETED 不停） |
/// | `add rax,rsi` / `add rax,0x10` / `add rsi,0x10` | 下一组：`pos += stride + 16`，`stride += 16` |
///
/// ## `max_groups` 为什么存在
///
/// 真机器码没有组数上限 —— 表里没有 EMPTY 时它**无限探测**。本函数为**可终止**而带上限，
/// 合法表（hashbrown 不变式：7/8 装载率 ⇒ 必有 EMPTY）在 `(mask+1)/16 + 1` 组内必停；
/// 超限返回 [`Probe::NoEmptySlot`]，与真机器码"永不返回"一一对应（已单独测）。
///
/// `ctrl` 必须至少 `mask + 1 + 16` 字节（hashbrown 的镜像尾部，`movdqu` 会读过界）；
/// `buckets[i]` = 桶 i 的 key。
#[must_use]
pub fn hashbrown_find_u32(
    hash: u64,
    mask: usize,
    ctrl: &[u8],
    buckets: &[u32],
    key: u32,
    max_groups: usize,
) -> Probe {
    let h2 = ((hash >> 57) as u8) & 0x7f;
    let mut pos = (hash as usize) & mask;
    let mut stride = 0usize;
    let mut groups = 0usize;
    loop {
        groups += 1;
        if groups > max_groups {
            return Probe::NoEmptySlot;
        }
        // 1) 组内 h2 匹配的位，按位下标**升序**逐个比 key（真机器码用 tzcnt 循环）
        for bit in 0..16usize {
            if ctrl[pos + bit] == h2 {
                let idx = (pos + bit) & mask;
                if buckets[idx] == key {
                    return Probe::Hit(idx);
                }
            }
        }
        // 2) 组内有 EMPTY ⇒ 到此为止（**只有 0xFF**）
        if ctrl[pos..pos + 16].iter().any(|&c| c == 0xff) {
            return Probe::Miss;
        }
        // 3) 下一组（与真机器码同序：先加旧 stride 再加 16，然后 stride += 16）
        pos = pos.wrapping_add(stride).wrapping_add(16) & mask;
        stride += 16;
    }
}

/// SipHash-1-3（c = 1 压缩轮 / d = 3 终结轮），消息 = 一个 u32 的 **4 字节小端**。**逐位**档。
///
/// 真机器码有两份**同一算法**的实现，本轮把两份都跑了：
/// * S10 的 **D 相内联**那份（99 条，单块最大；`rol 13/16/17/21/32` 的 SipRound 链 + 标准常数）；
/// * **out-of-line** 那份（一个独立的小函数，`movdqu [rdi]` 装 k0/k1 后同样进 SipRound）。
///
/// ⇒ 60 例上两份**逐值相等**（`--controls` 的 C1），且都等于本函数的输出
/// （`fixtures/f3_heavy2_rest_truth.tsv` 里 `SIP13_INLINE` 与 `SIP13_CALL` 各 60 行）。
///
/// ⚠ **这是 std 的 `SipHasher13` 语义**（`RandomState::hash_one::<u32>` 的产物），不是"我挑的哈希"：
/// 上面那两份真机器码用的就是 SipHash 的两个标准初始化常数（`0x736f6d6570736575` / `0x646f72616e646f6d`）。
#[must_use]
pub fn sip13_hash_u32(k0: u64, k1: u64, v: u32) -> u64 {
    #[inline(always)]
    fn sipround(st: &mut [u64; 4]) {
        let [ref mut v0, ref mut v1, ref mut v2, ref mut v3] = *st;
        *v0 = v0.wrapping_add(*v1);
        *v1 = v1.rotate_left(13);
        *v1 ^= *v0;
        *v0 = v0.rotate_left(32);
        *v2 = v2.wrapping_add(*v3);
        *v3 = v3.rotate_left(16);
        *v3 ^= *v2;
        *v0 = v0.wrapping_add(*v3);
        *v3 = v3.rotate_left(21);
        *v3 ^= *v0;
        *v2 = v2.wrapping_add(*v1);
        *v1 = v1.rotate_left(17);
        *v1 ^= *v2;
        *v2 = v2.rotate_left(32);
    }
    let mut st = [
        k0 ^ 0x736f_6d65_7073_6575,
        k1 ^ 0x646f_7261_6e64_6f6d,
        k0 ^ 0x6c79_6765_6e65_7261,
        k1 ^ 0x7465_6462_7974_6573,
    ];
    // 消息只有 4 字节 ⇒ 无完整 8 字节块，只走尾块（b = (len & 0xff) << 56 | 尾字节）
    let m = (4u64 << 56) | v_le32(v);
    st[3] ^= m;
    sipround(&mut st); // c = 1
    st[0] ^= m;
    st[2] ^= 0xff;
    sipround(&mut st); // d = 3
    sipround(&mut st);
    sipround(&mut st);
    st[0] ^ st[1] ^ st[2] ^ st[3]
}

#[inline(always)]
fn v_le32(v: u32) -> u64 {
    u64::from(v.to_le_bytes()[0])
        | (u64::from(v.to_le_bytes()[1]) << 8)
        | (u64::from(v.to_le_bytes()[2]) << 16)
        | (u64::from(v.to_le_bytes()[3]) << 24)
}

/// S10 的 **C 相**用来算"距离"的那个两参数函数的**行为**：`sqrt(a*a + b*b)`。**逐位**档。
///
/// ⚠ **符号名未知，而且它**不是**标准 `hypot`** —— 这条是本轮**先判错后纠**的（预注册 §6.1 写成了
/// hypot，`docs/06-verification.md` (6-176) 的勘误里记了全过程）：小值 (3,4)→5 两种算法都给 5，**区分不了**；
/// 到溢出量级才分得开 —— 真函数 `(1e200, 1e200) = inf`、`(1e-200, 1e-200) = 0`，
/// 而 libm `hypot` 分别给 `1.414213562373095e200` / `1.414213562373095e-200`。
/// ⇒ 它是**朴素** `sqrt(a²+b²)`（会溢出/下溢），16 例里与 `hypot` 有 5 例位模式不同。
///
/// 我方实现照抄"先平方相加再开方"，**不**改用 `hypot`（改了就不是原版行为了）。
#[must_use]
pub fn sqrt_sumsq(a: f64, b: f64) -> f64 {
    (a * a + b * b).sqrt()
}

// ---------------------------------------------------------------------------
// S10 的**循环骨架**（观测档：结构/步长/边界都指到指令，但数值由数据决定，无法端到端对拍）
// ---------------------------------------------------------------------------

/// S10 外层循环的**记录步长**（字节）。**观测**：栈槽 `[rsp+0x198]` 每轮 `+0x20` 后与终点比。
pub const SHOT_RECORD_STRIDE: usize = 32;

/// S10 外层循环的**迭代次数**：`(end - start) / 32`，向下取整。**观测**档。
///
/// 真机器码用 **等值**比较退出（`add r14,0x20` 后 `cmp r14,rbx` / `je`），
/// **不是** `>=` ⇒ 若 `end - start` 不是 32 的整数倍，原版**不会**退出循环（这是它的行为，不是 bug）。
/// 所以这里返回 `None` 表示"原版在这个输入上不终止"，别把它当成"0 次"。
#[must_use]
pub fn shot_record_iterations(start: usize, end: usize) -> Option<usize> {
    let n = end.wrapping_sub(start) / SHOT_RECORD_STRIDE;
    if end.wrapping_sub(start) % SHOT_RECORD_STRIDE == 0 {
        Some(n)
    } else {
        None
    }
}

/// S10 **B/D 相**的**早退谓词**：这个桶要不要跳过。**观测**档。
///
/// 两条跳过判据（真机器码里是连续两条 `je`，都在探测 hash 之前）：
/// 1. 桶值首 4 字节 `v_key` 与当前记录的 `record_key` **相等** ⇒ 跳过（`cmp r12d,[rsp+0x40]` / `je`）；
/// 2. 另一张表**空**（`items == 0`）⇒ 跳过（`cmp qword [table+0x30],0` / `je`）。
///
/// ⇒ 这条谓词是"自跳过 + 空表短路"，**不是**"去重"或"过滤自己"之类需要额外语义的说法。
#[must_use]
pub fn shot_bucket_skip(v_key: u32, record_key: u32, other_table_items: usize) -> bool {
    v_key == record_key || other_table_items == 0
}

/// S10 **C 相**归约循环的迭代次数 = **恰好**记录里的那个长度（`cmp [rsp+8],r15` / `jne`）。**观测**。
///
/// 这是本函数里**唯一**一个"计数式"内层循环 —— 其余内层循环（二分、探测组步进）都是"条件式"。
/// 长度来自 `record.+0x10`（数据给出）⇒ 函数体内**没有**常量上界。
#[must_use]
pub fn shot_reduction_iterations(len: usize) -> usize {
    len
}

/// S10 **C 相**二分查找的**步数上界** = `ceil(log2(len)) + 1`（`lo=0, hi=len-1` 的闭区间二分）。**观测**。
///
/// 依据：`[rsp+0x158] = record.+0x10 - 1`（`sub rcx,1` 后存）、`lo = r15 = 0`、
/// `mid = (lo+hi)>>1`、收缩一侧后 `lo = mid` 或 `hi = mid`（`mov r15,rdi` / `mov rax,rdi`）。
/// `len < 3` 时真机器码**跳过**二分（`cmp qword [rsp+8],3` / `jb`）⇒ 步数 0。
#[must_use]
pub fn shot_binary_search_max_steps(len: usize) -> u32 {
    if len < 3 {
        return 0;
    }
    // 照抄真机器码的闭区间二分（**退出在底部**：`lea rcx,[r15+1]; cmp rax,rcx; jbe exit`），
    // 并且每轮取**较大的那一侧** —— 这样数出来的就是精确的最坏步数，不是近似公式。
    let mut lo = 0usize;
    let mut hi = len - 1;
    let mut steps = 0u32;
    while hi > lo + 1 {
        let mid = lo + (hi - lo) / 2;
        if hi - mid >= mid - lo {
            lo = mid;
        } else {
            hi = mid;
        }
        steps += 1;
    }
    steps
}

/// S11 的**分流闸**：累加结果 `len >= 2` 走主继续，否则走另一支。**观测**档。
///
/// 依据：`cmp rbx,2` + `jae`（**无符号** ≥，不是 `>`，也不是有符号）。
#[must_use]
pub fn shot_result_gate(len: usize) -> bool {
    len >= 2
}

// ---------------------------------------------------------------------------
// T129（`docs/06-verification.md` (6-176)）：S7 / S9 / S11 —— **结构落码**（观测档，非逐位）
// ---------------------------------------------------------------------------
//
// 这三段做的是"搬运 / 闸 / 分流"，**没有可值级对拍的算术**（理由逐条写在下面）。
// 所以本节的交付形态是：①能指到指令的结构常数与闸 ②把它们写成可断言的形态
// ③明确写清"这条断言为什么只能是结构性的"。

/// **S7**：把 S3 那张 32 B 快照表**整段** append 进结果表所需的**字节数**。**观测**档。
///
/// 依据：`0x3c3b28 shl rdi,5`（目的偏移 = 已有长度 × 32）+ `0x3c3b34 shl rdx,5` +
/// `0x3c3b3b call *memcpy`（`(dst, src, n)` 三参数）⇒ n = 条数 × 32。
///
/// 记录中有进程指针。跨进程只比较已定义字段与路径内容。
#[must_use]
pub fn s7_append_bytes(count: usize) -> usize {
    count * std::mem::size_of::<ShotPath>()
}

/// **S9**。`0x3c34f9` 的零值旁路只跳过裁剪与挖洞。`0x3c3c85`
/// 与 `0x3c3c89` 重新取位置和生命表，继续按采样路径扫描目标。
#[must_use]
pub fn s9_takes_bypass(config_enabled: bool) -> bool {
    !config_enabled
}

/// **S11**。`0x3c48af` 比较结果数，至少两项才在 `0x3c53bd` 分派排序。
#[must_use]
pub fn s11_moves_result_vec(len: usize) -> bool {
    shot_result_gate(len)
}

#[cfg(test)]
mod heavy2_tests {
    //! T115（`docs/06-verification.md` (6-162)）：段级"输入 → 输出"断言 + 逐位真值回放。
    //!
    //! 真值两条来源：
    //!  1. **反汇编常数/分支**（写死在下面每条的注释里，地址可复核）；
    //!  2. **段级值级对拍**：`fixtures/f3_heavy2_segtruth.tsv` —— 真机器码在 unicorn 下
    //!     段内单步执行得到的输出。生成器 `tools/heavy2_seg_truth.py`，正/负对照见 `--controls`。
    use super::*;

    /// S6 像素换算：`col = sat_i32(1000*x/50 + 500)`、`row = sat_i32(1000*y/50 + 300)`。
    #[test]
    fn mask_pixel_matches_disasm_arithmetic() {
        // 棋盘原点 (0,0) → 掩膜中心 (500, 300)（`addsd 500.0` / `addsd 300.0`）
        assert_eq!(mask_pixel(0.0, 0.0), (500, 300));
        // x = 25 上界 → 1000*25/50 + 500 = 1000 ⇒ 正好出界（`cmp eax,0x3e7; ja`）
        assert_eq!(mask_pixel(25.0, 0.0), (1000, 300));
        assert_eq!(mask_slot(25.0, 0.0), None);
        // x = 24.95 → 999
        assert_eq!(mask_pixel(24.95, 0.0), (999, 300));
        assert!(mask_slot(24.95, 0.0).is_some());
        // y = 15 上界 → 300 + 300 = 600 ⇒ 出界（`cmp ecx,0x257; ja`，599 = 0x257）
        assert_eq!(mask_pixel(0.0, 15.0), (500, 600));
        assert_eq!(mask_slot(0.0, 15.0), None);
        assert!(mask_slot(0.0, 14.95).is_some());
        // NaN：`ucomisd xmm0,xmm0` + `jp` ⇒ 该分量退回 0（不是 saturating 的 MIN/MAX）
        assert_eq!(mask_pixel(f64::NAN, 0.0).0, 0);
        // ±inf：`maxsd/minsd` 饱和到 i32 两端
        assert_eq!(mask_pixel(f64::INFINITY, 0.0).0, i32::MAX);
        assert_eq!(mask_pixel(f64::NEG_INFINITY, 0.0).0, i32::MIN);
    }

    /// 掩膜口径：`0xFF` = 空；画布外 = 命中（`0x3c3868 ja` 那一支）。
    #[test]
    fn mask_allows_canvas_and_ff() {
        let mut mask = vec![0xffu8; 1000 * 600];
        assert!(mask_allows(&mask, 0.0, 0.0));
        // 把中心那格写成 1（S6 的初始化就是写 1：`0x3c37a5 mov byte [rax+r15],1`）
        let idx = mask_slot(0.0, 0.0).unwrap();
        mask[idx] = 1;
        assert!(!mask_allows(&mask, 0.0, 0.0));
        // 画布外
        assert!(!mask_allows(&mask, 100.0, 0.0));
    }

    #[test]
    fn shot_layout() {
        use std::mem::{offset_of, size_of};
        assert_eq!(size_of::<ShotPath>(), 32);
        assert_eq!(size_of::<GraphwarShotResult>(), 32);
        assert_eq!(size_of::<ShotConfig>(), 64);
        assert_eq!(offset_of!(ShotConfig, step), 0);
        assert_eq!(offset_of!(ShotConfig, mask), 8);
        assert_eq!(offset_of!(ShotConfig, positions), 16);
        assert_eq!(offset_of!(ShotConfig, life), 24);
        assert_eq!(offset_of!(ShotConfig, turn), 32);
        assert_eq!(offset_of!(ShotConfig, functions), 40);
        assert_eq!(offset_of!(ShotConfig, teams), 48);
        assert_eq!(offset_of!(ShotConfig, rasterize_obstacles), 56);
        assert_eq!(offset_of!(ShotConfig, count_obstacles), 59);
    }
}

#[cfg(test)]
mod heavy2_seg_tests {
    //! T115（`docs/06-verification.md` (6-162)）：**段级值级对拍**（预注册的 J4）。
    //!
    //! 真值来源：`0x3c2bc0` 里那三对像素换算的**真机器码**，在 unicorn 下**段内单步执行**
    //! 得到的出参（`tools/heavy2_seg_truth.py`，执行体 = `tools/crossarch_emu.py::X86`，
    //! 与 `docs/06` 那 88 条「逐位」结论**同一个执行体**）。
    //! 这里逐行回放，比的是 [`mask_pixel`] 与本实现 —— **不是**我方实现自证。
    //!
    //! 三段是同一套换算的三个副本（`docs/08` §11 登记的三对），所以同一输入必须同结果：
    //!
    //! | 段 | 指令范围 | 出参寄存器 |
    //! |---|---|---|
    //! | `PX_A` | `0x3c37ee..0x3c3863` | `eax`=col, `ecx`=row |
    //! | `PX_B` | `0x3c39b6..0x3c3a29` | `edi`=col, `r8d`=row |
    //! | `PX_C` | `0x3c4eab..0x3c4f1e` | `edi`=col, `r10d`=row |
    use super::mask_pixel;

    const TRUTH: &str = include_str!("../re/fixtures/f3_heavy2_segtruth.tsv");

    fn rows() -> Vec<(String, u64, u64, i32, i32)> {
        let mut out = Vec::new();
        let mut header = true;
        for line in TRUTH.lines() {
            let line = line.trim_end_matches('\r');
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            if header {
                header = false; // 表头
                continue;
            }
            let f: Vec<&str> = line.split('\t').collect();
            assert_eq!(f.len(), 6, "真值表列数不对：{line}");
            out.push((
                f[0].to_string(),
                u64::from_str_radix(f[2], 16).expect("x_bits"),
                u64::from_str_radix(f[3], 16).expect("y_bits"),
                // 出参寄存器值按 u32 存（`-inf` 饱和成 `-2147483648` = `0x80000000`），
                // 回放时按 32 位**位模式**转 i32，不做符号解释。
                f[4].parse::<u32>().expect("col") as i32,
                f[5].parse::<u32>().expect("row") as i32,
            ));
        }
        assert!(!out.is_empty(), "真值表是空的 —— 夹具坏了");
        out
    }

    /// 三段 × 100 例（含 ±0 / ±inf / NaN / 次正规 / 1 ulp 邻域）逐例逐位相等。
    #[test]
    fn pixel_conversion_matches_real_machine_code() {
        let rs = rows();
        let mut n = 0;
        for (seg, xb, yb, col, row) in rs {
            let x = f64::from_bits(xb);
            let y = f64::from_bits(yb);
            let got = mask_pixel(x, y);
            assert_eq!(
                got, (col, row),
                "seg={seg} x={x:?} y={y:?}（位模式 {xb:016x}/{yb:016x}）\
                 真机器码给 ({col},{row})，我方给 {got:?}"
            );
            n += 1;
        }
        assert_eq!(n, 300, "真值表应 300 行（3 段 × 100 例），实际 {n}");
    }

    /// 三副本必须给出**同一结果**（`docs/08` §11 说这是同一套换算抄了三遍）。
    /// 真值表里三段的用例集相同，所以按 (x,y) 分组后必须 3 条一致。
    #[test]
    fn three_copies_agree() {
        use std::collections::HashMap;
        let mut g: HashMap<(u64, u64), Vec<i32>> = HashMap::new();
        for (seg, xb, yb, col, row) in rows() {
            let _ = seg;
            let e = g.entry((xb, yb)).or_default();
            e.push(col);
            e.push(row);
        }
        for (k, v) in g {
            assert_eq!(v.len(), 6, "同一输入应来自 3 段 = 6 个数，实际 {v:?}");
            let (c, r) = (v[0], v[1]);
            for i in (2..6).step_by(2) {
                assert_eq!((v[i], v[i + 1]), (c, r), "输入 {k:016x?} 三段不一致：{v:?}");
            }
        }
    }

    /// 负对照（真值侧）：`20.0 * x + 500.0` 与真值**必须**有差 —— 这是"不能简化运算顺序"的实测依据。
    /// 预注册负对照实测：`x = 24.949999999999996`（`0x3c37ee` 那一段）真值 **999**，`20x+500` 给 **998**。
    #[test]
    fn naive_twenty_times_x_is_actually_different() {
        // 预注册负对照点名的输入（`tools/heavy2_seg_truth.py --controls` 的 负2 实测那一例）
        let x = 24.949999999999996_f64;
        let truth = mask_pixel(x, 0.0).0;
        let naive = (20.0 * x + 500.0) as i32;
        assert_eq!(truth, 999, "真值必须来自 `1000*x/50+500`");
        assert_eq!(naive, 998, "`20*x+500` 少一次舍入，差 1 格");
        assert_ne!(truth, naive);
    }
}

#[cfg(test)]
mod heavy2_rest {
    //! T129（`docs/06-verification.md` (6-176)）：T115 遗留 6 段里**能值级对拍**的部分 —— 逐行回放
    //! `fixtures/f3_heavy2_rest_truth.tsv`。
    //!
    //! 真值不是我方实现自证：夹具由 `tools/heavy2_rest_truth.py` 把**真机器码**装进 unicorn
    //! 逐例执行得到（正/负对照 C1–C4 见该脚本 `--controls`）。
    //!
    //! 这里断言的是**位模式全等**（f64 走 `to_bits()`），不是"数值接近"。
    use super::*;

    const TSV: &str = include_str!("../re/fixtures/f3_heavy2_rest_truth.tsv");

    struct Row {
        target: String,
        case: u64,
        i1: u64,
        i2: u64,
        i3: u64,
        i4: String,
        i5: String,
        o1: u64,
        o2: u64,
    }

    fn rows() -> Vec<Row> {
        let mut out = Vec::new();
        for line in TSV.lines() {
            if line.starts_with('#') || line.starts_with("target\t") || line.is_empty() {
                continue;
            }
            let f: Vec<&str> = line.split('\t').collect();
            assert_eq!(f.len(), 9, "夹具列数应为 9，实际 {}：{line}", f.len());
            out.push(Row {
                target: f[0].to_string(),
                case: u64::from_str_radix(f[1], 10).unwrap(),
                i1: u64::from_str_radix(f[2], 16).unwrap(),
                i2: u64::from_str_radix(f[3], 16).unwrap(),
                i3: u64::from_str_radix(f[4], 16).unwrap(),
                i4: f[5].to_string(),
                i5: f[6].to_string(),
                o1: u64::from_str_radix(f[7], 16).unwrap(),
                o2: u64::from_str_radix(f[8], 16).unwrap(),
            });
        }
        out
    }

    fn hex_bytes(s: &str) -> Vec<u8> {
        (0..s.len() / 2)
            .map(|i| u8::from_str_radix(&s[i * 2..i * 2 + 2], 16).unwrap())
            .collect()
    }

    fn hex_u32s(s: &str) -> Vec<u32> {
        let b = hex_bytes(s);
        b.chunks_exact(4)
            .map(|c| u32::from_le_bytes([c[0], c[1], c[2], c[3]]))
            .collect()
    }

    /// 两份**同一算法**的真机器码（S10 内联那份 + out-of-line 那份）都必须与本函数逐值相等。
    #[test]
    fn sip13_matches_real_machine_code() {
        let mut n = 0;
        for r in rows() {
            if r.target != "SIP13_INLINE" && r.target != "SIP13_CALL" {
                continue;
            }
            let got = sip13_hash_u32(r.i1, r.i2, r.i3 as u32);
            assert_eq!(
                got, r.o1,
                "{} case {}: k0={:#x} k1={:#x} v={} 真机器码 {:#018x}，我方 {:#018x}",
                r.target, r.case, r.i1, r.i2, r.i3, r.o1, got
            );
            n += 1;
        }
        assert_eq!(n, 120, "SipHash 夹具应 120 行（内联 60 + out-of-line 60），实际 {n}");
    }

    /// S12 与 S13 的探测：命中下标 / 未命中 / 无空槽三种结局逐例相等。
    #[test]
    fn hashbrown_probe_matches_real_machine_code() {
        let mut n_hit = 0;
        let mut n_miss = 0;
        let mut n_spin = 0;
        let mut n = 0;
        for r in rows() {
            if r.target != "HB_PROBE_S12" && r.target != "HB_PROBE_S13" {
                continue;
            }
            let mask = r.i3 as usize;
            let ctrl_raw = hex_bytes(&r.i4);
            // hashbrown 的 ctrl 数组有 `bucket_mask + 1 + Group::WIDTH` 字节（尾部镜像前 16 字节）
            let mut ctrl = ctrl_raw.clone();
            ctrl.extend_from_slice(&ctrl_raw[..16]);
            let buckets = hex_u32s(&r.i5);
            assert_eq!(buckets.len(), mask + 1, "桶数应 = mask+1");
            let max_groups = (mask + 1) / 16 + 2;
            let got = hashbrown_find_u32(r.i1, mask, &ctrl, &buckets, r.i2 as u32, max_groups);
            let (code, idx) = match got {
                Probe::Hit(i) => (1u64, i as u64),
                Probe::Miss => (0u64, 0xFFFF_FFFFu64),
                Probe::NoEmptySlot => (2u64, 0xFFFF_FFFFu64),
            };
            assert_eq!(
                (code, idx),
                (r.o2, r.o1),
                "{} case {}: hash={:#x} key={:#x} mask={} 真机器码 (o2={}, o1={:#x})，我方 (o2={}, o1={:#x})",
                r.target, r.case, r.i1, r.i2, mask, r.o2, r.o1, code, idx
            );
            match code {
                1 => n_hit += 1,
                0 => n_miss += 1,
                _ => n_spin += 1,
            }
            n += 1;
        }
        assert_eq!(n, 22, "探测夹具应 22 行（11 例 × 2 个实例），实际 {n}");
        // 造表时有 4 个命中用例（T1 两个 + T2 两个），×2 个实例 = 8；其余是未命中 / 无空槽
        assert_eq!((n_hit, n_miss, n_spin), (8, 12, 2),
                   "三种结局的样本数应与造表一致（hit=8 miss=12 spin=2）");
    }

    /// C 相那个两参数距离函数的**行为** = `sqrt(a*a + b*b)`；与真机器码逐位相等。
    #[test]
    fn sqrt_sumsq_matches_real_machine_code() {
        let mut n = 0;
        for r in rows() {
            if r.target != "SQRT_SUMSQ" {
                continue;
            }
            let a = f64::from_bits(r.i1);
            let b = f64::from_bits(r.i2);
            let got = sqrt_sumsq(a, b).to_bits();
            assert_eq!(
                got, r.o1,
                "SQRT_SUMSQ case {}: ({a:?},{b:?}) 真机器码 {:#018x}，我方 {:#018x}",
                r.case, r.o1, got
            );
            n += 1;
        }
        assert_eq!(n, 16, "距离函数夹具应 16 行，实际 {n}");
    }

    /// **负对照（最重要的那条）**：这个两参数函数**不是** `hypot`。
    ///
    /// 小值区分不了（(3,4) 两种都给 5）—— 所以"看起来像 hypot"的判据是**假**的。
    /// 溢出量级才分得开：真函数 `(1e200,1e200) = inf`，`hypot = 1.414e200`。
    #[test]
    fn distance_fn_is_not_hypot() {
        let naive = sqrt_sumsq(1e200, 1e200);
        assert!(naive.is_infinite(), "朴素 sqrt(a²+b²) 在 1e200 处必须溢出成 inf");
        // libm hypot 不溢出（这里用标准库 `hypot` 作对照；std 的 f64::hypot 即 libm）
        let h = 1e200f64.hypot(1e200);
        assert!(h.is_finite() && (h - 1.414213562373095e200).abs() < 1e186,
                "hypot 应给 1.414e200，实际 {h}");
        assert_ne!(naive.to_bits(), h.to_bits(), "两者位模式必须不同 ⇒ 原版不是 hypot");
        // 小值上两者相同：这就是当初误判成 hypot 的原因，写进断言防止别人重犯
        assert_eq!(sqrt_sumsq(3.0, 4.0).to_bits(), 3.0f64.hypot(4.0).to_bits());
    }

    /// S10 的迭代/上界：**结构**断言（观测档，数值由数据决定，无法端到端对拍）。
    #[test]
    fn s10_loop_bounds_from_structure() {
        // 外层：等值退出 ⇒ 只有 32 的整数倍才有确定次数
        assert_eq!(shot_record_iterations(0x1000, 0x1040), Some(2));
        assert_eq!(shot_record_iterations(0x1000, 0x1000), Some(0));
        assert_eq!(shot_record_iterations(0x1000, 0x1020 + 1), None,
                   "非 32 整数倍 ⇒ 原版用 je 比较，循环不终止（不是 bug，是这个函数的行为）");
        assert_eq!(SHOT_RECORD_STRIDE, 32);
        // C 相归约：恰好 len 次；二分：len<3 不二分
        assert_eq!(shot_reduction_iterations(0), 0);
        assert_eq!(shot_reduction_iterations(7), 7);
        assert_eq!(shot_binary_search_max_steps(0), 0);
        assert_eq!(shot_binary_search_max_steps(2), 0);
        assert_eq!(shot_binary_search_max_steps(3), 1);
        assert_eq!(shot_binary_search_max_steps(17), 4);
        // 早退谓词：同键 or 另一张表空
        assert!(shot_bucket_skip(7, 7, 5));
        assert!(shot_bucket_skip(7, 9, 0));
        assert!(!shot_bucket_skip(7, 9, 5));
        // S11 的闸是**无符号** ≥ 2
        assert!(!shot_result_gate(0));
        assert!(!shot_result_gate(1));
        assert!(shot_result_gate(2));
    }

    /// S7 / S9 / S11 的**结构**断言（观测档）。
    ///
    /// ⚠ 这三段**不能**值级对拍，理由逐条写在这里（预注册 §3 的 V5 之外的原因）：
    /// * S7 搬的是**指针/整段内存**（`memcpy(dst, src, n*32)`），没有数值结果；
    /// * S9 只有"换一组来源 + 跳转"，判据是一个 bool；
    /// * S11 只搬 `{cap,ptr,len}` 三个机器字 + 一次 `Lazy` 初始化。
    /// ⇒ 它们的断言**只能**是结构性的（步长/闸方向/字段宽度），拿"我方做同样的事"当真值就是自证。
    #[test]
    fn s7_s9_s11_structure() {
        // S7：整段 append 的字节数 = 条数 × 32（`shl rdi,5` / `shl rdx,5`）
        assert_eq!(std::mem::size_of::<ShotPath>(), 32);
        assert_eq!(s7_append_bytes(0), 0);
        assert_eq!(s7_append_bytes(3), 96);
        // S9：旁路判据是 `config+0x3a == 0`
        assert!(s9_takes_bypass(false));
        assert!(!s9_takes_bypass(true));
        // S11：闸是**无符号** ≥ 2（不是 > 2，也不是 > 1 的有符号版本）
        assert_eq!(s11_moves_result_vec(1), false);
        assert_eq!(s11_moves_result_vec(2), true);
        assert_eq!(std::mem::size_of::<GraphwarShotResult>(), 32);
    }
}
