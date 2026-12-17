# Reverse-Engineering Annotations: `src/graphwar_shot_calculator.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_shot_calculator.rs`)
- **Current location**: `src/graphwar_shot_calculator.rs`
- **Migrated comment lines**: 447 full-line comments (182 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L2`

```rust
//! 函数修正、曲线采样与多条路径的结算。
//! Linux 0x3c2530、0x3c2bc0、0x3c5c50、0x3c5f70。见 docs/04 和 docs/05。
```

### `L531–L543`

```rust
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
```

### `L1379–L1384`

```rust
//! T115（`docs/06-verification.md` (6-162)）：段级"输入 → 输出"断言 + 逐位真值回放。
//!
//! 真值两条来源：
//!  1. **反汇编常数/分支**（写死在下面每条的注释里，地址可复核）；
//!  2. **段级值级对拍**：`fixtures/f3_heavy2_segtruth.tsv` —— 真机器码在 unicorn 下
//!     段内单步执行得到的输出。生成器 `tools/heavy2_seg_truth.py`，正/负对照见 `--controls`。
```

### `L1442–L1455`

```rust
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
```

### `L1544–L1550`

```rust
//! T129（`docs/06-verification.md` (6-176)）：T115 遗留 6 段里**能值级对拍**的部分 —— 逐行回放
//! `fixtures/f3_heavy2_rest_truth.tsv`。
//!
//! 真值不是我方实现自证：夹具由 `tools/heavy2_rest_truth.py` 把**真机器码**装进 unicorn
//! 逐例执行得到（正/负对照 C1–C4 见该脚本 `--controls`）。
//!
//! 这里断言的是**位模式全等**（f64 走 `to_bits()`），不是"数值接近"。
```

## Item & Inline Reverse-Engineering Comments

### `L12` — mod settle

```rust
/// 开火结算的"停止点 + 致死"那一半（原版同一个文件，我方按主题拆出）。
```

### `L15` — fn correction(tokens: &[Token], x0: f64, y0: f64, flip: bool) -> f64

```rust
/// 修正常数 `c = y0 - f(±x0)`；实际射击使用 `f(x) + c`。
```

### `L20` — fn correction_text(tokens: &[Token], x0: f64, y0: f64, flip: bool) -> String

```rust
/// 右下角那行字：`" + 0.591"` / `" - 1.000"` / `" + NaN"`（3 位小数）。
```

### `L26` — `fn format_offset(c: f64) -> String`

```rust
// 0x3c6043 的无序比较和 -0.0 均走加号。先格式化数字，再扩充 3 字节前缀。
```

### `L34` — fn shifted_tokens(tokens: &[Token], c: f64) -> Vec<Token>

```rust
/// 把 `f(x)+c` 表示成前缀 token 列表。
```

### `L41` — fn shot_points(

```rust
/// 端到端：一次射击产生的点序列。
```

### `L52–L53` — `fn shot_points(`

```rust
// 0x3c2530 对空 token 也采样。实战普通模式先在 0x470eb0 中写入
// 带偏移量的文本，微分方程模式将空输入当作零导数。见 room_cycle_truth。
```

### `L68` — fn shot_default(text: &str, x0: f64, y0: f64) -> Vec<(f64, f64)>

```rust
/// 便捷封装：服务端步长 + 普通模式。
```

### `L81–L88`

```rust
// ---------------------------------------------------------------------------
// 开火模拟：把三块已验证的积木拼起来
// ---------------------------------------------------------------------------
//
// 组成：掩膜（创建 + 光栅化障碍）→ 点序列（采点）→ 逐点查掩膜。
//
// 以下 simulate 是离线单发辅助入口。原版多发结算 0x3c2bc0 的同名实现
// 在本文件下方的 calculate_shot_results，逐点交错、位置扫描和延迟执行见 docs/05。
```

### `L92` — struct Obstacle

```rust
/// 障碍物：游戏坐标中心 + 半径（单位与 `size` 相同）。
```

### `L100` — struct ShotOutcome

```rust
/// 开火模拟结果。
```

### `L103` — `struct ShotOutcome`

```rust
/// 命中的点序号（`0` = 起点）；未命中为 `None`。
```

### `L105` — `struct ShotOutcome`

```rust
/// 点序列长度。
```

### `L109–L112` — fn simulate(

```rust
/// 跑一次模拟：先按障碍建掩膜，再沿点序列逐点查。
///
/// 起点本身通常落在开火士兵身上；这里**不**做"忽略起点"的特殊处理——
/// 掩膜里只有调用方给的障碍，所以起点是否命中取决于障碍怎么给。
```

### `L131` — const MASK_BYTES: usize = CANVAS_W as usize * CANVAS_H as usize

```rust
/// 掩膜尺寸，供外部校验缓冲区。
```

### `L138–L149` — `mod tests`

```rust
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
```

### `L151–L152` — fn no_obstacles_means_no_hit()
- Scope: `mod tests`

```rust
/// `sin(x)` + 修正、从 (5,2)、step=0.01、不反向：真二进制给 **2471** 点，
/// 末点 = `(4038ff851eb85168, 40069903c94a8282)`；整条点数组 FNV 另记在夹具表里。
```

### `L157` — `mod tests > fn no_obstacles_means_no_hit()`

```rust
// ★ 改前只有 `point_count > 100`（近乎恒真）；现在钉真二进制的点数
```

### `L159` — `mod tests > fn no_obstacles_means_no_hit()`

```rust
// 点值也钉住（真采样器逐位输出）
```

### `L170–L174` — fn obstacle_on_the_curve_is_hit()
- Scope: `mod tests`

```rust
/// 曲线上放障碍 ⇒ 命中。
///
/// 真值（`unicorn`）：`c` 位 = `4007abe07d78264d`；障碍中心 `ob.y` 位 = `400f961525825a2c`；
/// 真掩膜 + 真点数组 + 真单点碰撞 ⇒ **首个命中点序号 341**，
/// 该点坐标 = `(401ed5c28f5c2946, 400f965100411e3c)`。
```

### `L177` — `mod tests > fn obstacle_on_the_curve_is_hit()`

```rust
// sin(x) 在 x=5 附近 y≈-0.959 + 修正 2.9589 ≈ 2.0（起点在曲线上）
```

### `L188` — `mod tests > fn obstacle_on_the_curve_is_hit()`

```rust
// ★ 改前只有 `is_some()` / `> 1`；现在钉真二进制判出来的序号与坐标
```

### `L198–L201` — fn obstacle_away_from_the_curve_is_missed()
- Scope: `mod tests`

```rust
/// 障碍远离曲线 ⇒ 不命中（真二进制：整条 2471 点里一个都不撞）。
///
/// 改前这条只有 `hit_index == None`：**实现退化成"弹道只剩 1 点"时也会绿**
/// （`AGENTS.md` §0.5 引的那次事故就是这种退化）。现在同时钉点数。
```

### `L209` — `mod tests > fn obstacle_away_from_the_curve_is_missed()`

```rust
// ★ 真采样器：这条弹道是 2471 点（不是 1 点、也不是 0 点）
```

### `L222–L239` — fn corrected_text(text: &str, x0: f64, y0: f64, flip: bool) -> String

```rust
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
```

### `L244–L274`

```rust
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
```

### `L276` — fn point_budget(step: f64) -> i32

```rust
/// 0x3c25bd..0x3c25f1。预算只计新点，保留浮点到整数的饱和语义。
```

### `L284–L285` — fn calculate_function_offset(function: &MathFunction, start: &[f64; 2], flip: bool) -> f64
- Scope: `impl GraphwarShotCalculator`

```rust
/// Windows RVA 0x120410。Linux 0x3c6003..0x3c6035 内联了相同的过程。
/// 仅对起点的 x 取反，代入的 y 和 dy 都是正零。
```

### `L291–L295` — fn calculate_function(
- Scope: `impl GraphwarShotCalculator`

```rust
/// `GraphwarShotCalculator::calculate_function`（Linux **`0x3c2530`** / arm64 `0x3b5374`）
///
/// 0x3c255d..0x3c259b 从空 Vec 推入首点。空指针占位值是 8，首次扩容为 4 个点。
/// 0x3c25f5 按模式分支。每个新点最多试 100 次，步长是目标弦长。
/// 0x3c25a4 只反转计算中的 x，写回时恢复。两平台的调用点见 tools/sampler_oracle.py。
```

### `L315` — `impl GraphwarShotCalculator > fn calculate_function(`

```rust
// Linux 0x3c262f / Android 0x3b5430 在重试循环之外。
```

### `L347` — `impl GraphwarShotCalculator > fn calculate_function(`

```rust
// 0x3c2a0a..0x3c2a4d。半步未严格缩短时两端都要重设。
```

### `L374–L389` — fn calculate_function_offset_str(text: &str, start: &[f64; 2], flip: bool) -> String
- Scope: `impl GraphwarShotCalculator`

```rust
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
```

### `L395–L414` — fn calculate_corrected_function(text: &str, start: &[f64; 2], flip: bool) -> String
- Scope: `impl GraphwarShotCalculator`

```rust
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
```

### `L424` — `impl GraphwarShotCalculator > fn calculate_corrected_function(text: &str, start: &[f64; 2], flip: bool) -> String`

```rust
// 0x3c5e3d..0x3c5eef 按原文长度分配，补括号和追加偏移会分别触发扩容。
```

### `L438` — fn correction_matches_captured_text_234()
- Scope: `mod correction_tests`

```rust
/// 真实抓包样本：士兵 234 用 `0.00` 开火，修正文本是 `0.00 + 4.638`。
```

### `L447` — fn correction_matches_captured_text_231()
- Scope: `mod correction_tests`

```rust
/// 真实抓包样本：士兵 231 用空函数开火，修正文本是 ` + 10.990`。
```

### `L456–L460` — fn correction_operator_carries_the_sign_of_the_constant()
- Scope: `mod correction_tests`

```rust
/// **符号**的回归：`c < 0` 时运算符是 `" - "`，不是 `" + -"`。
///
/// 三条都是原始字节流抓包的**原文**（`docs/127` §2；`start_x/start_y` 取自同一回合的
/// `FunctionPoints`）。旧实现（写死 `" + "`）在 182/203 这两条上会给出
/// `" + -3.686"` / `" + -11.416"`，真机从没这么写过。
```

### `L463` — `mod correction_tests > fn correction_operator_carries_the_sign_of_the_constant()`

```rust
// 帧 182/183：士兵 231（Team1 ⇒ flip=false）空函数 ⇒ c = y0 = -3.6861
```

### `L469` — `mod correction_tests > fn correction_operator_carries_the_sign_of_the_constant()`

```rust
// 帧 203/204：士兵 233（Team2 ⇒ flip=true）曲线 + 负常数
```

### `L475` — `mod correction_tests > fn correction_operator_carries_the_sign_of_the_constant()`

```rust
// 帧 143/144：士兵 230 空函数，同一条链上的另一个负样本
```

### `L481` — `mod correction_tests > fn correction_operator_carries_the_sign_of_the_constant()`

```rust
// 正号那一侧照旧（帧 161/162，flip=true）
```

### `L489` — fn correction_keeps_the_nan_branch()
- Scope: `mod correction_tests`

```rust
/// NaN 仍走 `+` 那一侧（`correction_text` 的既有行为，别被上面的符号分支带跑）。
```

### `L494` — `mod correction_tests > fn correction_keeps_the_nan_branch()`

```rust
// 正/负两侧的定值（c = 2.000 / -2.000）
```

### `L499` — fn captured_shot_endpoints_lie_on_our_trajectory()
- Scope: `mod correction_tests`

```rust
/// 抓到的弹道终点必须落在我们算出的轨迹上（这两发都是水平直线）。
```

### `L502–L503` — `mod correction_tests > fn captured_shot_endpoints_lie_on_our_trajectory()`

```rust
// (起点 x, 起点 y, 抓到的终点 x, 终点 y, 是否反向)
// 方向由实测确定：第一发向左（flip=true），第二发向右（flip=false）
```

### `L511` — `mod correction_tests > fn captured_shot_endpoints_lie_on_our_trajectory()`

```rust
// 水平直线：整条轨迹 y 恒等于修正后的常数
```

### `L512` — inline: `let c = y0;`

```rust
// f(x)=0 ⇒ 修正后恒为 y0
```

### `L515` — `mod correction_tests > fn captured_shot_endpoints_lie_on_our_trajectory()`

```rust
// 抓到的爆炸点 y 与轨迹一致（抓到的是三位小数）
```

### `L517` — `mod correction_tests > fn captured_shot_endpoints_lie_on_our_trajectory()`

```rust
// 终点 x 必须落在轨迹覆盖的 x 区间内
```

### `L548` — fn table() -> (Vec<&'static str>, Vec<Vec<&'static str>>)
- Scope: `mod denom_truth_tests`

```rust
// ---------------------------------------------------------------- TSV 读
```

### `L578` — fn bits(h: &str) -> f64
- Scope: `mod denom_truth_tests`

```rust
// ---------------------------------------------------------------- 工具
```

### `L613` — fn tag_fn(t: u64) -> Function
- Scope: `mod denom_truth_tests`

```rust
/// token tag -> `Function`（原程序 tag 编号，见 `src/lib.rs::Function` 的 `repr(u64)`）。
```

### `L640` — fn parse_tokens(field: &str) -> Vec<Token>
- Scope: `mod denom_truth_tests`

```rust
/// `tag:valuebits;...` -> token 列表（空串 = 空 token 流）。
```

### `L654–L657` — fn calculate_function_matches_real_machine_code()
- Scope: `mod denom_truth_tests`

```rust
// ---------------------------------------------------------------- ① 采样器
/// `calculate_function`（`0x3c2530`）20 组值级对拍。
///
/// 空 token 也进入求值器。初始 y 为 0 时 V1-06/07/08 与常量 0 的 V1-01 同轨。
```

### `L722–L724` — fn corrected_function_matches_real_machine_code()
- Scope: `mod denom_truth_tests`

```rust
// ---------------------------------------------------------------- ② 修正量外壳
/// `calculate_corrected_function`（`0x3c5c50`）+ `calculate_function_offset_str`
/// （`0x3c5f70`）44 组的**逐字节**对拍（`S2S3` 33 + `S2S3-extra` 11）。
```

### `L749–L750` — `mod denom_truth_tests > fn corrected_function_matches_real_machine_code()`

```rust
// 第 4 参在真二进制里按 **bool** 解释（`r8b`；`flag=0x100` 的低字节是 0 ⇒ 不 flip，
// 见 V2-14/V2-15）—— 不是 mode。
```

### `L788` — fn corrected_function_quirks_from_real_binary()
- Scope: `mod denom_truth_tests`

```rust
/// 可读版：真二进制给的三条关键行为（值取自 `fixtures/denom_drawers_math_truth.tsv`）。
```

### `L791` — `mod denom_truth_tests > fn corrected_function_quirks_from_real_binary()`

```rust
// ① 原文**逐字**保留（大写/空格都不规范化）：`X^3`, `x ^ 3`, `x^3   `（V2-08/07/09）
```

### `L804` — `mod denom_truth_tests > fn corrected_function_quirks_from_real_binary()`

```rust
// ② 未闭合的 `(` 会被补 `)`，多余的 `)` 原样留着（V3-01/02/03/05/06/07）
```

### `L829–L830` — `mod denom_truth_tests > fn corrected_function_quirks_from_real_binary()`

```rust
// ③ 边界：`c = -0.0` 走 `+` 分支但把 `-0.0` 原样格式化（V3-08）；
//    `±inf` 打印 `inf`（V3-09/10）；NaN 走 `+`（V2-21）
```

### `L847` — `mod denom_truth_tests > fn corrected_function_quirks_from_real_binary()`

```rust
// ④ 第 4 参是 **bool**，不是 mode：低字节 0 的 0x100 ⇒ 不反向（V2-14 真值是 `+ 2.402`）
```

### `L856` — `mod denom_truth_tests > fn corrected_function_quirks_from_real_binary()`

```rust
// ⑤ 旧 API 也跟着修好了（之前只 `format!("{}{}")`，不补括号）
```

### `L861–L866`

```rust
// ---------------------------------------------------------------------------
// 原版 `GraphwarShotCalculator::calculate_shot_results`（Linux `0x3c2bc0`）
// ---------------------------------------------------------------------------
//
// 旧分段图见 fixtures/f3_heavy2_segments.tsv。指针字段由构造器 0x51eb90
// 的复制顺序和评分器 0x51a750 的调用实参共同确定。
```

### `L875–L876` — struct ShotConfig

```rust
/// Linux `0x3c2bc0` 的第二参数，64 字节。真开火在 `0x4717ef..0x471825`
/// 开启裁剪和挖洞。评分在 `0x51eb90` 禁止挖洞，裁剪和穿障计数互斥。
```

### `L893` — struct ShotPath

```rust
/// 0x3c2d5e..0x3c2d89。前三个机器字是 Vec 的容量、指针、长度。
```

### `L902–L903` — enum GraphwarShotResult

```rust
/// Android 符号给出类型名。Linux 返回的每项均为 32 字节，Vec 容量的
/// 高位空域表示其余四个变体。变体名按消费行为命名，原名未知。
```

### `L907` — `enum GraphwarShotResult`

```rust
/// 0x8000…0000。命中掩膜的点也保留在 Path 中。
```

### `L909` — `enum GraphwarShotResult`

```rust
/// 0x8000…0001。对同一目标只保留最小下标。
```

### `L911` — `enum GraphwarShotResult`

```rust
/// 0x8000…0002。距离只在这条分支返回，未扫描到任何点时为 f64::MAX。
```

### `L913` — `enum GraphwarShotResult`

```rust
/// 0x8000…0003。全局首次命中下标之前落入障碍的点数。
```

### `L917–L938` — fn mask_pixel(x: f64, y: f64) -> (i32, i32)

```rust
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
```

### `L941–L942` — `fn mask_pixel(x: f64, y: f64) -> (i32, i32)`

```rust
// 三步顺序照抄指令流：`mulsd 1000.0` → `divsd 50.0` → `addsd 500.0|300.0`
// （**不能**写成 `20.0 * x`：那样只有一次舍入，1 ulp 就不保证）
```

### `L945–L946` — `fn mask_pixel(x: f64, y: f64) -> (i32, i32)`

```rust
// NaN ⇒ 0（`ucomisd xmm0,xmm0` + `jp` 跳过整个饱和块，eax/ecx 保持先前置的 0）；
// 其余走 saturating 转换（`maxsd`/`minsd`/`cvttsd2si` 三件套）。
```

### `L952–L956` — fn mask_slot(x: f64, y: f64) -> Option<usize>

```rust
/// 掩膜槽位：越界（`col > 999` / `row > 599`）返回 `None`。**观测**档。
///
/// 依据：`0x3c3863 cmp eax,0x3e7` + `ja`、`0x3c386a cmp ecx,0x257` + `ja`，
/// 越界直接跳到 `0x3c3898`（= 当作"挡住"或继续别的处理，见 [`mask_allows`]）；
/// 否则 `0x3c3876 imul ecx,ecx,0x3e8` + `0x3c387e add rdi,rcx` ⇒ `idx = row*1000 + col`。
```

### `L966–L971` — fn mask_allows(mask: &[u8], x: f64, y: f64) -> bool

```rust
/// 弹道在 `(x, y)` 处能否继续：`true` = 可通行。**观测**档。
///
/// 依据：`0x3c3881 cmp rsi,rdi`（`rsi` = 掩膜长度）+ `jbe 0x3c55e1`（越界 panic）
/// 之后 `0x3c388a mov rax,[rbp+0x20]` + `0x3c388e cmp byte [rax+rdi],0xff` + `je` 继续
/// ⇒ **`0xFF` = 空**；而**像素越界**（`col>999 || row>599`）在 `0x3c3868`/`0x3c3870` 就 `ja` 走了
/// "不继续"那一支 ⇒ **画布外算命中**（与 `0x3f15b0` 的 `is_obstacle` 同义，`docs/08` §11）。
```

### `L981–L982` — fn probe(&self, target: u32, PosDef
- Scope: `impl ShotPath`

```rust
/// 0x3c4030..0x3c43e6。二分保留靠近射手的端点，随后只扫到远端边界。
/// 未命中时这里的最小距离可能大于整条轨迹的最近距离。
```

### `L1016–L1018` — fn remove_duplicate_hits(mut contacts: Vec<GraphwarShotResult>) -> Vec<GraphwarShotResult>
- Scope: `impl GraphwarShotCalculator`

```rust
/// Linux `0x3c4876..0x3c4bdb`、Android `0x3b6ae0..0x3b6d3c` 内联。
/// Mac 的两个闭包分别保留了 `sort_by` 和 `Vec::retain` 的调用名。
/// 只传入目标扫描产生的记录。同下标保留扫描顺序，距离记录不参与去重。
```

### `L1038–L1039` — fn calculate_shot_results(cfg: &ShotConfig) -> Vec<GraphwarShotResult>
- Scope: `impl GraphwarShotCalculator`

```rust
/// Linux `0x3c2bc0`，由实战 `0x471825` 和 AI `0x51a9a1` 共用。
/// 观测见 `tools/evolutionator_oracle.py`。入表的函数已完成偏移修正。
```

### `L1056–L1057` — `impl GraphwarShotCalculator > fn calculate_shot_results(cfg: &ShotConfig) -> Vec<GraphwarShotResult>`

```rust
// 0x3c34f9..0x3c3c51。按采样下标交错。较早的路径在本轮挖出的洞
// 会立即改变后续路径的碰撞结果。禁用裁剪仍执行后面的目标检测。
```

### `L1075` — `impl GraphwarShotCalculator > fn calculate_shot_results(cfg: &ShotConfig) -> Vec<GraphwarShotResult>`

```rust
// 0x3c3cd0..0x3c4762。每条路径按位置表的桶序检查存活目标。
```

### `L1088` — `impl GraphwarShotCalculator > fn calculate_shot_results(cfg: &ShotConfig) -> Vec<GraphwarShotResult>`

```rust
// 0x3c4c80..0x3c50c5。所有路径共用一个截止点，不含命中点本身。
```

### `L1106–L1112`

```rust
// ---------------------------------------------------------------------------
// T129（`docs/06-verification.md` (6-176)）：T115 遗留的 6 段 —— **S12/S13 探测** + **S10 的 hash/距离**
// ---------------------------------------------------------------------------
//
// 这一段只落**能值级对拍**的部分（真值 = `fixtures/f3_heavy2_rest_truth.tsv`，
// 生成器 `tools/heavy2_rest_truth.py`，执行体 = 真机器码 + unicorn；正/负对照 `--controls` 全过）。
// 段结构（块图 / 回边 / 早退）见 `fixtures/f3_heavy2_s10_bbmap.tsv` 与 `fixtures/shotsolver_rest_plan.txt`。
```

### `L1114–L1117` — enum Probe

```rust
/// S12/S13 的 **hashbrown 探测**结果（元素 4 字节 ⇒ `HashSet<u32>` 形态）。**逐位**档。
///
/// 三段真机器码在 unicorn 下逐例对拍（`tests::heavy2_rest` 的 `HB_PROBE_S12`/`HB_PROBE_S13` 行）：
/// 12 例 × 2 个实例 = 24 例，命中下标与"未命中/无空槽"全部逐例相等。
```

### `L1120` — `enum Probe`

```rust
/// 命中：给出**桶下标**（`(pos + bit) & mask`）。
```

### `L1122` — `enum Probe`

```rust
/// 未命中：探测到**含 EMPTY 控制字节（`0xFF`）的组**为止。
```

### `L1124–L1126` — `enum Probe`

```rust
/// 组内**一个 `0xFF` 都没有** ⇒ 真机器码在这里**永不返回**（本轮实测：指令预算耗尽）。
/// 真实 hashbrown 保证每张表至少一个 EMPTY，所以这个分支在合法表上不可达；
/// 它存在只是为了把"这条负结论"写成可测的形态，而不是假装它不存在。
```

### `L1131` — fn is_hit(self) -> bool
- Scope: `impl Probe`

```rust
/// 是否命中（对拍夹具里 `out2 = 1` 的编码）。
```

### `L1137–L1158` — fn hashbrown_find_u32(

```rust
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
```

### `L1177` — `fn hashbrown_find_u32(`

```rust
// 1) 组内 h2 匹配的位，按位下标**升序**逐个比 key（真机器码用 tzcnt 循环）
```

### `L1186` — `fn hashbrown_find_u32(`

```rust
// 2) 组内有 EMPTY ⇒ 到此为止（**只有 0xFF**）
```

### `L1190` — `fn hashbrown_find_u32(`

```rust
// 3) 下一组（与真机器码同序：先加旧 stride 再加 16，然后 stride += 16）
```

### `L1196–L1206` — fn sip13_hash_u32(k0: u64, k1: u64, v: u32) -> u64

```rust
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
```

### `L1233` — `fn sip13_hash_u32(k0: u64, k1: u64, v: u32) -> u64`

```rust
// 消息只有 4 字节 ⇒ 无完整 8 字节块，只走尾块（b = (len & 0xff) << 56 | 尾字节）
```

### `L1236` — inline: `sipround(&mut st);`

```rust
// c = 1
```

### `L1239` — inline: `sipround(&mut st);`

```rust
// d = 3
```

### `L1253–L1261` — fn sqrt_sumsq(a: f64, b: f64) -> f64

```rust
/// S10 的 **C 相**用来算"距离"的那个两参数函数的**行为**：`sqrt(a*a + b*b)`。**逐位**档。
///
/// ⚠ **符号名未知，而且它**不是**标准 `hypot`** —— 这条是本轮**先判错后纠**的（预注册 §6.1 写成了
/// hypot，`docs/06-verification.md` (6-176) 的勘误里记了全过程）：小值 (3,4)→5 两种算法都给 5，**区分不了**；
/// 到溢出量级才分得开 —— 真函数 `(1e200, 1e200) = inf`、`(1e-200, 1e-200) = 0`，
/// 而 libm `hypot` 分别给 `1.414213562373095e200` / `1.414213562373095e-200`。
/// ⇒ 它是**朴素** `sqrt(a²+b²)`（会溢出/下溢），16 例里与 `hypot` 有 5 例位模式不同。
///
/// 我方实现照抄"先平方相加再开方"，**不**改用 `hypot`（改了就不是原版行为了）。
```

### `L1267–L1269`

```rust
// ---------------------------------------------------------------------------
// S10 的**循环骨架**（观测档：结构/步长/边界都指到指令，但数值由数据决定，无法端到端对拍）
// ---------------------------------------------------------------------------
```

### `L1271` — const SHOT_RECORD_STRIDE: usize = 32

```rust
/// S10 外层循环的**记录步长**（字节）。**观测**：栈槽 `[rsp+0x198]` 每轮 `+0x20` 后与终点比。
```

### `L1274–L1278` — fn shot_record_iterations(start: usize, end: usize) -> Option<usize>

```rust
/// S10 外层循环的**迭代次数**：`(end - start) / 32`，向下取整。**观测**档。
///
/// 真机器码用 **等值**比较退出（`add r14,0x20` 后 `cmp r14,rbx` / `je`），
/// **不是** `>=` ⇒ 若 `end - start` 不是 32 的整数倍，原版**不会**退出循环（这是它的行为，不是 bug）。
/// 所以这里返回 `None` 表示"原版在这个输入上不终止"，别把它当成"0 次"。
```

### `L1289–L1295` — fn shot_bucket_skip(v_key: u32, record_key: u32, other_table_items: usize) -> bool

```rust
/// S10 **B/D 相**的**早退谓词**：这个桶要不要跳过。**观测**档。
///
/// 两条跳过判据（真机器码里是连续两条 `je`，都在探测 hash 之前）：
/// 1. 桶值首 4 字节 `v_key` 与当前记录的 `record_key` **相等** ⇒ 跳过（`cmp r12d,[rsp+0x40]` / `je`）；
/// 2. 另一张表**空**（`items == 0`）⇒ 跳过（`cmp qword [table+0x30],0` / `je`）。
///
/// ⇒ 这条谓词是"自跳过 + 空表短路"，**不是**"去重"或"过滤自己"之类需要额外语义的说法。
```

### `L1301–L1304` — fn shot_reduction_iterations(len: usize) -> usize

```rust
/// S10 **C 相**归约循环的迭代次数 = **恰好**记录里的那个长度（`cmp [rsp+8],r15` / `jne`）。**观测**。
///
/// 这是本函数里**唯一**一个"计数式"内层循环 —— 其余内层循环（二分、探测组步进）都是"条件式"。
/// 长度来自 `record.+0x10`（数据给出）⇒ 函数体内**没有**常量上界。
```

### `L1310–L1314` — fn shot_binary_search_max_steps(len: usize) -> u32

```rust
/// S10 **C 相**二分查找的**步数上界** = `ceil(log2(len)) + 1`（`lo=0, hi=len-1` 的闭区间二分）。**观测**。
///
/// 依据：`[rsp+0x158] = record.+0x10 - 1`（`sub rcx,1` 后存）、`lo = r15 = 0`、
/// `mid = (lo+hi)>>1`、收缩一侧后 `lo = mid` 或 `hi = mid`（`mov r15,rdi` / `mov rax,rdi`）。
/// `len < 3` 时真机器码**跳过**二分（`cmp qword [rsp+8],3` / `jb`）⇒ 步数 0。
```

### `L1320–L1321` — `fn shot_binary_search_max_steps(len: usize) -> u32`

```rust
// 照抄真机器码的闭区间二分（**退出在底部**：`lea rcx,[r15+1]; cmp rax,rcx; jbe exit`），
// 并且每轮取**较大的那一侧** —— 这样数出来的就是精确的最坏步数，不是近似公式。
```

### `L1337–L1339` — fn shot_result_gate(len: usize) -> bool

```rust
/// S11 的**分流闸**：累加结果 `len >= 2` 走主继续，否则走另一支。**观测**档。
///
/// 依据：`cmp rbx,2` + `jae`（**无符号** ≥，不是 `>`，也不是有符号）。
```

### `L1345–L1351`

```rust
// ---------------------------------------------------------------------------
// T129（`docs/06-verification.md` (6-176)）：S7 / S9 / S11 —— **结构落码**（观测档，非逐位）
// ---------------------------------------------------------------------------
//
// 这三段做的是"搬运 / 闸 / 分流"，**没有可值级对拍的算术**（理由逐条写在下面）。
// 所以本节的交付形态是：①能指到指令的结构常数与闸 ②把它们写成可断言的形态
// ③明确写清"这条断言为什么只能是结构性的"。
```

### `L1353–L1358` — fn s7_append_bytes(count: usize) -> usize

```rust
/// **S7**：把 S3 那张 32 B 快照表**整段** append 进结果表所需的**字节数**。**观测**档。
///
/// 依据：`0x3c3b28 shl rdi,5`（目的偏移 = 已有长度 × 32）+ `0x3c3b34 shl rdx,5` +
/// `0x3c3b3b call *memcpy`（`(dst, src, n)` 三参数）⇒ n = 条数 × 32。
///
/// 记录中有进程指针。跨进程只比较已定义字段与路径内容。
```

### `L1364–L1365` — fn s9_takes_bypass(config_enabled: bool) -> bool

```rust
/// **S9**。`0x3c34f9` 的零值旁路只跳过裁剪与挖洞。`0x3c3c85`
/// 与 `0x3c3c89` 重新取位置和生命表，继续按采样路径扫描目标。
```

### `L1371` — fn s11_moves_result_vec(len: usize) -> bool

```rust
/// **S11**。`0x3c48af` 比较结果数，至少两项才在 `0x3c53bd` 分派排序。
```

### `L1387` — fn mask_pixel_matches_disasm_arithmetic()
- Scope: `mod heavy2_tests`

```rust
/// S6 像素换算：`col = sat_i32(1000*x/50 + 500)`、`row = sat_i32(1000*y/50 + 300)`。
```

### `L1390` — `mod heavy2_tests > fn mask_pixel_matches_disasm_arithmetic()`

```rust
// 棋盘原点 (0,0) → 掩膜中心 (500, 300)（`addsd 500.0` / `addsd 300.0`）
```

### `L1392` — `mod heavy2_tests > fn mask_pixel_matches_disasm_arithmetic()`

```rust
// x = 25 上界 → 1000*25/50 + 500 = 1000 ⇒ 正好出界（`cmp eax,0x3e7; ja`）
```

### `L1395` — `mod heavy2_tests > fn mask_pixel_matches_disasm_arithmetic()`

```rust
// x = 24.95 → 999
```

### `L1398` — `mod heavy2_tests > fn mask_pixel_matches_disasm_arithmetic()`

```rust
// y = 15 上界 → 300 + 300 = 600 ⇒ 出界（`cmp ecx,0x257; ja`，599 = 0x257）
```

### `L1402` — `mod heavy2_tests > fn mask_pixel_matches_disasm_arithmetic()`

```rust
// NaN：`ucomisd xmm0,xmm0` + `jp` ⇒ 该分量退回 0（不是 saturating 的 MIN/MAX）
```

### `L1404` — `mod heavy2_tests > fn mask_pixel_matches_disasm_arithmetic()`

```rust
// ±inf：`maxsd/minsd` 饱和到 i32 两端
```

### `L1409` — fn mask_allows_canvas_and_ff()
- Scope: `mod heavy2_tests`

```rust
/// 掩膜口径：`0xFF` = 空；画布外 = 命中（`0x3c3868 ja` 那一支）。
```

### `L1414` — `mod heavy2_tests > fn mask_allows_canvas_and_ff()`

```rust
// 把中心那格写成 1（S6 的初始化就是写 1：`0x3c37a5 mov byte [rax+r15],1`）
```

### `L1418` — `mod heavy2_tests > fn mask_allows_canvas_and_ff()`

```rust
// 画布外
```

### `L1469` — inline: `header = false;`

```rust
// 表头
```

### `L1478–L1479` — `mod heavy2_seg_tests > fn rows() -> Vec<(String, u64, u64, i32, i32)>`

```rust
// 出参寄存器值按 u32 存（`-inf` 饱和成 `-2147483648` = `0x80000000`），
// 回放时按 32 位**位模式**转 i32，不做符号解释。
```

### `L1488` — fn pixel_conversion_matches_real_machine_code()
- Scope: `mod heavy2_seg_tests`

```rust
/// 三段 × 100 例（含 ±0 / ±inf / NaN / 次正规 / 1 ulp 邻域）逐例逐位相等。
```

### `L1507–L1508` — fn three_copies_agree()
- Scope: `mod heavy2_seg_tests`

```rust
/// 三副本必须给出**同一结果**（`docs/08` §11 说这是同一套换算抄了三遍）。
/// 真值表里三段的用例集相同，所以按 (x,y) 分组后必须 3 条一致。
```

### `L1528–L1529` — fn naive_twenty_times_x_is_actually_different()
- Scope: `mod heavy2_seg_tests`

```rust
/// 负对照（真值侧）：`20.0 * x + 500.0` 与真值**必须**有差 —— 这是"不能简化运算顺序"的实测依据。
/// 预注册负对照实测：`x = 24.949999999999996`（`0x3c37ee` 那一段）真值 **999**，`20x+500` 给 **998**。
```

### `L1532` — `mod heavy2_seg_tests > fn naive_twenty_times_x_is_actually_different()`

```rust
// 预注册负对照点名的输入（`tools/heavy2_seg_truth.py --controls` 的 负2 实测那一例）
```

### `L1603` — fn sip13_matches_real_machine_code()
- Scope: `mod heavy2_rest`

```rust
/// 两份**同一算法**的真机器码（S10 内联那份 + out-of-line 那份）都必须与本函数逐值相等。
```

### `L1622` — fn hashbrown_probe_matches_real_machine_code()
- Scope: `mod heavy2_rest`

```rust
/// S12 与 S13 的探测：命中下标 / 未命中 / 无空槽三种结局逐例相等。
```

### `L1635` — `mod heavy2_rest > fn hashbrown_probe_matches_real_machine_code()`

```rust
// hashbrown 的 ctrl 数组有 `bucket_mask + 1 + Group::WIDTH` 字节（尾部镜像前 16 字节）
```

### `L1661` — `mod heavy2_rest > fn hashbrown_probe_matches_real_machine_code()`

```rust
// 造表时有 4 个命中用例（T1 两个 + T2 两个），×2 个实例 = 8；其余是未命中 / 无空槽
```

### `L1666` — fn sqrt_sumsq_matches_real_machine_code()
- Scope: `mod heavy2_rest`

```rust
/// C 相那个两参数距离函数的**行为** = `sqrt(a*a + b*b)`；与真机器码逐位相等。
```

### `L1687–L1690` — fn distance_fn_is_not_hypot()
- Scope: `mod heavy2_rest`

```rust
/// **负对照（最重要的那条）**：这个两参数函数**不是** `hypot`。
///
/// 小值区分不了（(3,4) 两种都给 5）—— 所以"看起来像 hypot"的判据是**假**的。
/// 溢出量级才分得开：真函数 `(1e200,1e200) = inf`，`hypot = 1.414e200`。
```

### `L1695` — `mod heavy2_rest > fn distance_fn_is_not_hypot()`

```rust
// libm hypot 不溢出（这里用标准库 `hypot` 作对照；std 的 f64::hypot 即 libm）
```

### `L1700` — `mod heavy2_rest > fn distance_fn_is_not_hypot()`

```rust
// 小值上两者相同：这就是当初误判成 hypot 的原因，写进断言防止别人重犯
```

### `L1704` — fn s10_loop_bounds_from_structure()
- Scope: `mod heavy2_rest`

```rust
/// S10 的迭代/上界：**结构**断言（观测档，数值由数据决定，无法端到端对拍）。
```

### `L1707` — `mod heavy2_rest > fn s10_loop_bounds_from_structure()`

```rust
// 外层：等值退出 ⇒ 只有 32 的整数倍才有确定次数
```

### `L1713` — `mod heavy2_rest > fn s10_loop_bounds_from_structure()`

```rust
// C 相归约：恰好 len 次；二分：len<3 不二分
```

### `L1720` — `mod heavy2_rest > fn s10_loop_bounds_from_structure()`

```rust
// 早退谓词：同键 or 另一张表空
```

### `L1724` — `mod heavy2_rest > fn s10_loop_bounds_from_structure()`

```rust
// S11 的闸是**无符号** ≥ 2
```

### `L1730–L1736` — fn s7_s9_s11_structure()
- Scope: `mod heavy2_rest`

```rust
/// S7 / S9 / S11 的**结构**断言（观测档）。
///
/// ⚠ 这三段**不能**值级对拍，理由逐条写在这里（预注册 §3 的 V5 之外的原因）：
/// * S7 搬的是**指针/整段内存**（`memcpy(dst, src, n*32)`），没有数值结果；
/// * S9 只有"换一组来源 + 跳转"，判据是一个 bool；
/// * S11 只搬 `{cap,ptr,len}` 三个机器字 + 一次 `Lazy` 初始化。
/// ⇒ 它们的断言**只能**是结构性的（步长/闸方向/字段宽度），拿"我方做同样的事"当真值就是自证。
```

### `L1739` — `mod heavy2_rest > fn s7_s9_s11_structure()`

```rust
// S7：整段 append 的字节数 = 条数 × 32（`shl rdi,5` / `shl rdx,5`）
```

### `L1743` — `mod heavy2_rest > fn s7_s9_s11_structure()`

```rust
// S9：旁路判据是 `config+0x3a == 0`
```

### `L1746` — `mod heavy2_rest > fn s7_s9_s11_structure()`

```rust
// S11：闸是**无符号** ≥ 2（不是 > 2，也不是 > 1 的有符号版本）
```
