# Reverse-Engineering Annotations: `src/graphwar_shot_calculator/settle.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_shot_calculator/settle.rs`)
- **Current location**: `re/scaffold/shot_settle.rs (legacy scaffold moved out of src/)`
- **Migrated comment lines**: 177 full-line comments (27 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L12`

```rust
//! 一次开火的完整结算：弹道 + 停止点 + 致死。
//!
//! 模型来自真实对局抓包（见 `docs/25`、`docs/30`）：
//!
//! * **障碍**决定弹道在哪里停：把障碍光栅化进掩膜，沿轨迹逐点查；
//! * **士兵**不挡弹道，只在弹道**经过其半径内**时被判定致死；
//! * 因此两者**不能**混在同一张掩膜里——这是 `docs/30` 纠正过的错误建模。
//!
//! 调用方负责：
//!
//! * 传入只含障碍的掩膜（`plane::empty_mask()` + 逐个 `rasterize`）；
//! * 传入**除射手本人以外**的士兵（射手不会打死自己，这一点由调用方保证）。
```

## Item & Inline Reverse-Engineering Comments

### `L18` — struct Target

```rust
/// 参与结算的士兵。
```

### `L27–L31` — struct Hit

```rust
/// 一次命中：谁、在弹道的哪个位置被扫过。
///
/// Windows 原版按完整 unsigned 采样索引稳定排序，再按实体保留第一次命中；
/// `arc` 只保留给显式的历史诊断策略，不作为生产死亡时间或排序依据。
/// 见 `fixtures/windows_execution_timing_truth.json`。
```

### `L34` — `struct Hit`

```rust
/// 被扫过的士兵 id。
```

### `L36` — `struct Hit`

```rust
/// 从起点沿弹道量到命中点的弧长（棋盘单位）。
```

### `L38` — `struct Hit`

```rust
/// 命中发生在第几个采样点（0 = 起点）。
```

### `L42` — struct ShotOutcome

```rust
/// 一次开火的结果。
```

### `L45` — `struct ShotOutcome`

```rust
/// 弹道点序列（含起点）。
```

### `L47–L48` — `struct ShotOutcome`

```rust
/// Count retained through the actual first blocking sample, including it.
/// The full sampler array above is preserved for existing geometry callers.
```

### `L50` — `struct ShotOutcome`

```rust
/// Exact zero-based final sample index; repeated coordinates do not identify it.
```

### `L52` — `struct ShotOutcome`

```rust
/// 弹道停止处的点（撞到障碍或到达边界）。
```

### `L54` — `struct ShotOutcome`

```rust
/// 是否因撞到障碍而停止（`false` 表示飞到边界/点用尽）。
```

### `L56` — `struct ShotOutcome`

```rust
/// 被判定致死的士兵，按**经过的先后顺序**。
```

### `L58` — `struct ShotOutcome`

```rust
/// 与 `killed` 一一对应的命中细节（弧长 + 采样点下标），顺序相同。
```

### `L62–L64` — fn resolve(

```rust
/// 结算一次开火。
///
/// `mask` 只应包含障碍；`targets` 不含射手本人。
```

### `L79` — fn resolve_owned(

```rust
/// 带"射手"的 [`resolve`]：见 [`resolve_points_owned`]。
```

### `L96–L111` — fn resolve_points(mask: &[u8], targets: &[Target], points: &[(f64, f64)]) -> ShotOutcome

```rust
/// 与 [`resolve`] 同一套规则，但**点序列由调用方给**（`docs/120`）。
///
/// 存在的理由只有一个：GDScript 那边已经拿着内核算好的点序列
/// （`path_calculate` 的返回值），没必要为了判命中再算一遍 ——
/// 更重要的是**不能**再算一遍：两次采样的输入只要有一点差别，客户端画的弹道
/// 和致死判定就会分家。规则本体只有这一份（[`resolve`] 也走这里）。
///
/// 规则逐条与 [`resolve`] 相同（`docs/30`）：
///
/// 1. 先按障碍截断（掩膜 `!= 0xFF`），再在含撞点的保留路径上判致死（`d < radius`）；
/// 2. 士兵**不**影响弹道，只有障碍让弹道停下；
/// 3. 同一士兵只记一次；`killed` 的顺序 = 弹道经过的先后。
///
/// `points` 用**棋盘坐标**，`mask` 是**像素空间**的 1000×600 掩膜；
/// 两者之间的换算在 [`crate::plane::is_occupied`] 里（`px = 20x+500`），
/// 本函数与调用方都**不要**再翻一次（`docs/120` §2）。
```

### `L116–L122` — fn resolve_points_owned(

```rust
/// 带"射手"的 [`resolve_points`]：`owner` 那个实体**不参与致死判定**。
///
/// 这是内核里原本缺失的那条规则（`docs/122` §4）。二进制在
/// **`0x3c4452`（有弹道点）与 `0x3c3e81`（空弹道）** 两处比较的都是开火记录
/// `+0x18` 的射手 id，**没有**"位置与起点重合"这种判据 ⇒ 这里也只比 id。
///
/// `None` = 不排除任何人（`api::hit_test` 的既有契约就是这样，16 条测试不动）。
```

### `L141–L143` — fn outcome_from_retained(

```rust
/// Windows calculate_shot_results first clips all paths, then scans entities
/// through the retained prefix (including the obstacle sample). RVA 0x11e646
/// stores I+1; 0x11e6b0 begins entity results; 0x11ec1f excludes only the owner.
```

### `L159` — `fn outcome_from_retained(`

```rust
// Original Windows 0x11ea27/0x11ea2c: radius > distance.
```

### `L172–L176` — fn resolve_points_interleaved(

```rust
/// Original Windows obstacle pass: outer sample index, inner input-function
/// order, with each hole immediately visible to later functions at the same I.
/// The working mask is private; actual terrain still changes only at H.
/// RVAs 0x11e1ea..0x11e3ba; evidence in windows_execution_timing_truth.json.
/// Input order is the caller's current-turn soldier order, never arc or owner ID.
```

### `L202–L227`

```rust
// ===========================================================================
// 坐标计算：**唯一**一份实现（`docs/06-verification.md` (6-30)）
// ===========================================================================
//
// 这一节把"函数原文 → 报文里所有坐标"的规则收成**一个入口**：
//
// ```text
// 原文 ──corrected_text──▶ (发出串, 采样串)
//                             │              │
//                             │              └─shot_points─▶ 点序列
//                             │                                  │
//                             │                        resolve_points_owned
//                             │                                  ▼
//                             └─────explosion_point──────  stop / blocked / killed / hits
//                                                        （爆炸点 = 挖洞点）
// ```
//
// **为什么要收**（工程债，`docs/142` §5 点名的"跨任务结构债"）：
// `game::Match` 与 `_scaffold::diffconv::ConvPredictor` 曾经各写一份坐标计算，
// 于是同一个分歧要先猜"是驱动错了还是内核错了"。现在驱动层只剩"驱动"：
// 它调 [`resolve_shot`]，自己**不碰任何算式**。
//
// 两处规则各自的证据在 `docs/06-verification.md` (6-25)（修正文本按 3 位小数印出来
// 再解析回去采样）与 §29（多出来的 `)` 要去掉、缺的要补齐）。本节的函数**不改**
// 既有 [`resolve`] / [`resolve_points_owned`] 的语义，只是把"两串文本 + 采样 + 爆炸点"
// 这条流水线也变成内核的一部分（`只加不改`）。
```

### `L229–L233` — struct CorrectedText

```rust
/// 一条函数原文对应的**两串**修正文本（`docs/06-verification.md` (6-29)）。
///
/// 为什么必须是两串：真值发出去的 `corrected_function` 是 `原文 + ")"×缺 + " ± c.ddd"`，
/// **只补不删**；而采样器吃的那一串必须把**没有配对**的 `)` 去掉 —— 我方
/// `math_function::parse` 遇到它会在原地截断，把追加的修正常数一起丢掉。
```

### `L236` — `struct CorrectedText`

```rust
/// 报文里发出去的那一串（`FunctionInfo.corrected_function`）。
```

### `L238` — `struct CorrectedText`

```rust
/// 采样器吃的那一串（喂给 [`crate::graphwar_shot_calculator::shot_points`]，不修正）。
```

### `L242` — fn unbalanced_brackets(text: &str) -> usize

```rust
/// 括号缺口：`(` 减 `)`，下限 0（多出来的 `)` 记成 0）。
```

### `L255` — fn balanced_texts(text: &str) -> (String, String)

```rust
/// 括号的两种处理：`(只补不删, 去掉没有配对的 ) 再补齐)`。
```

### `L270–L271` — `fn balanced_texts(text: &str) -> (String, String)`

```rust
// depth == 0 ⇒ 这条 `)` 没有配对：真解析器当噪声跳过，
// 我方 `parse` 会在这里截断（`docs/06-verification.md` (6-29)）。
```

### `L285–L291` — fn corrected_text(text: &str, x0: f64, y0: f64, flip: bool, mode: Mode) -> CorrectedText

```rust
/// 修正文本（两串）。
///
/// * `Mode::Ode`（DiffEq 局）：`corrected_function == function`，**不加后缀**
///   —— 回放 550/550 零例外，所以两串都等于原文；
/// * `Mode::Normal`：`to_text(parse(function)) + " ± c.ddd"`，其中 `c = y0 - f(±x0)`
///   按 **3 位小数**印出来，**采样器吃的就是印出来的文本**（`docs/06-verification.md` (6-25)：
///   这是 `end_x` 从 27/739 修到 605/739 的那一条）。
```

### `L300` — `fn corrected_text(text: &str, x0: f64, y0: f64, flip: bool, mode: Mode) -> CorrectedText`

```rust
// `c` 由**补完括号、去掉多余 `)`** 的树算：真解析器看的就是整条表达式。
```

### `L315–L323` — fn explosion_point(

```rust
/// 爆炸点（= 挖洞点）：拿**发出去的**那一串在 `x = ±stop.x` 处再求一次值。
///
/// 证据（`docs/06-verification.md` (6-24)、`docs/14` §12）：回放里 503/503 条 `DestroyObstacle` 的坐标与
/// 同一批 `EffectInfo(ExplosionEffect)` **逐位相同**；而它与采样停点的 y 最多差 ~5e-4，
/// 因为停点用**原文**采样，爆炸点用**印刷版修正文本**（常数只有 3 位小数）回代。
///
/// * `Mode::Ode`：`corrected == function`，回代无意义，爆炸点就是停点；
/// * 非有限值（NaN / ±inf）**一律回退到停点**：`±inf` 写进报文是 `"pos_y":-inf`，
///   不是合法 JSON，下游整条丢掉（`docs/06-verification.md` (6-25.7)）。回退值本身**不是**真值。
```

### `L337` — `fn explosion_point(`

```rust
// 修正文本写在射手自己的坐标系里，`flip` 的射手要把 x 取反再代。
```

### `L347–L349` — struct ShotGeometry

```rust
/// 一次开火的**全部几何**：点序列 + 停止点 / 致死 + 两串修正文本 + 爆炸点。
///
/// 驱动的报文只需要从这里取字段，**不需要**（也不允许）自己再算一遍。
```

### `L352` — `struct ShotGeometry`

```rust
/// 点序列 / 停止点 / 阻挡 / 致死（[`resolve_points_owned`] 的产物）。
```

### `L354` — `struct ShotGeometry`

```rust
/// 两串修正文本。
```

### `L356` — `struct ShotGeometry`

```rust
/// 爆炸点 = 挖洞点（[`explosion_point`]）。
```

### `L360–L363` — fn resolve_shot(

```rust
/// 内核里**唯一**的"一条函数原文 → 全部坐标"入口。
///
/// `mask` 只应包含障碍；`targets` 可以**包含射手本人**（`owner` 会在内核里被排除，
/// 只比 id，不比位置 —— 见 [`resolve_points_owned`] 的文档与 `docs/122` §4）。
```

### `L377` — `fn resolve_shot(`

```rust
// `apply_correction = false`：修正已经以**文本**形式在里面了（3 位小数那一版）。
```

### `L400` — inline: `let m = empty_mask();`

```rust
// 无障碍
```

### `L424–L430` — `mod tests`

```rust
// -----------------------------------------------------------------------
// 坐标计算只有一份（`docs/06-verification.md` (6-30)）
//
// 下面两条**机械**地把新入口钉在 `game.rs` 那两份既有实现上：
// 谁改动其中一边而另一边没跟上，这里立刻红。等 `game.rs` 下次被它的
// 负责人动到时，应当改成直接调本节，那时这两条就成了恒等式（可以删）。
// -----------------------------------------------------------------------
```

### `L432` — const CORPUS_TEXTS: &[(&str, f64, f64, bool)] = &[
- Scope: `mod tests`

```rust
/// 原文样本全部来自只读语料（名字即回放 id），覆盖四种括号形态。
```

### `L434` — `mod tests`

```rust
// 普通：0 常数、负常数
```

### `L437` — `mod tests`

```rust
// 缺 `)` 3 个（回放 1782642986）
```

### `L439` — `mod tests`

```rust
// 多 1 个 `)`（回放 1782675382#0）
```

### `L446` — `mod tests`

```rust
// 空函数（真值只发后缀）
```

### `L448` — `mod tests`

```rust
// 幂 / 三角函数混排
```

### `L456` — `mod tests > fn corrected_text_is_the_same_rule_as_the_kernel_copy()`

```rust
// `game.rs` 私有的两份实现（`pub(crate)`）：发出的串与采样的串。
```

### `L473` — `mod tests > fn explosion_point_is_the_same_rule_as_the_kernel_copy()`

```rust
// `game::hole_point(diff_eq, 原文, x0, y0, flip, stop)` 是既有实现。
```

### `L476` — `mod tests > fn explosion_point_is_the_same_rule_as_the_kernel_copy()`

```rust
// 空函数是**已知分歧**（见下一条测试），这里只比非空原文。
```

### `L486` — `mod tests > fn explosion_point_is_the_same_rule_as_the_kernel_copy()`

```rust
// DiffEq 局：两边都不重算
```

### `L495–L500` — fn empty_function_is_a_documented_divergence_with_game_rs()
- Scope: `mod tests`

```rust
/// **已知分歧**（不是 bug 掩盖，写成断言是为了它不许再偷偷变）：空函数。
///
/// `game::hole_point` 在**原文**解析为空时直接返回停点；本节按"拿发出去的
/// 那一串（`" - 3.686"`）在 `end_x` 处求值"处理，于是 y = 常数。
/// 后者与"客户端看到的就是印出来的那行字"一致，也是本轮**沿用**的收敛层
/// 现有行为（语料里 4 发）。要改的是 `game.rs` 那一侧（不在本任务范围）。
```

### `L507` — `mod tests > fn empty_function_is_a_documented_divergence_with_game_rs()`

```rust
// 本节：回代 = 常数
```

### `L509` — `mod tests > fn empty_function_is_a_documented_divergence_with_game_rs()`

```rust
// game.rs：原文为空 ⇒ 停点
```

### `L513` — fn explosion_point_falls_back_on_non_finite_values()
- Scope: `mod tests`

```rust
/// 非有限值不是坐标：`1/(0)` 的回代是 `±inf`，必须回退到停点。
```

### `L519` — `mod tests > fn explosion_point_falls_back_on_non_finite_values()`

```rust
// 负样本：有限值照常回代
```

### `L523` — fn resolve_shot_geometry_is_the_composition_of_its_parts()
- Scope: `mod tests`

```rust
/// [`resolve_shot`] 的几何与"手工拼积木"逐位相同（点序列 / stop / killed）。
```

### `L527` — `mod tests > fn resolve_shot_geometry_is_the_composition_of_its_parts()`

```rust
// 障碍在 +x 一侧，弹道打完 7 号之后撞上它
```

### `L555–L557`

```rust
// ---------------------------------------------------------------------------
// 事件生成：把结算结果变成协议消息
// ---------------------------------------------------------------------------
```

### `L559–L569` — enum ShotEvent

```rust
/// 一次开火会产生的协议事件（顺序即协议上的出现顺序）。
///
/// 依据真实抓包：
///
/// ```text
/// FunctionPoints -> LifeQueuedDeath -> EffectInfo(DeathEffect) -> ... -> EffectInfo(ExplosionEffect)
/// ```
///
/// 若弹道被障碍挡住，还会多一条 `QueueDestroyObstacle`（位置 = 停止点）。
/// **tick 值没有建模**：真实 tick 取决于弹丸飞行时间，尚未还原，
/// 所以这里不带 tick 字段，只保证种类与坐标一致。
```

### `L579` — fn events(owner_id: i64, x0: f64, y0: f64, outcome: &ShotOutcome, targets: &[Target]) -> V...

```rust
/// 由结算结果生成事件序列。
```

### `L590` — `fn events(owner_id: i64, x0: f64, y0: f64, outcome: &ShotOutcome, targets: &[Target]) -...`

```rust
// 死亡效果点在**士兵站立处**，不是弹道上的点（docs/30）
```
