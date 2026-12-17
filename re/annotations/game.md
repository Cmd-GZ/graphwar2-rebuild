# Reverse-Engineering Annotations: `src/game.rs`

- **Baseline source**: `master @ 670cee9f` (`src/game.rs`)
- **Current location**: `re/scaffold/game.rs (legacy scaffold moved out of src/)`
- **Migrated comment lines**: 1069 full-line comments (312 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L65`

```rust
//! 供回放分析和离线模拟使用的 [`OfflineMatch`]，旧调用名为 [`Match`]。
//! 实时房间由 [`GraphwarGameStateManager`] 从模块容器拉取共享数据。
//!
//! 离线输入包括
//!
//! * 房间状态（`server::RoomState`）
//! * 关卡障碍（用于建掩膜）
//! * 士兵（致死判定）
//! * tick 基准（`graphwar_tick_handler::tick_at`）
//! * **射手轮转**（`graphwar_turn_manager::TurnManager`）与**按士兵的 AI 进化**（`graphwar_function_evolutionator::SoldierEvolver`）
//!   —— 见下面的"接线"一节
//!
//! `Match::fire` 处理一次开火，产出**这条链路上要广播的消息**：
//!
//! ```text
//! FunctionPoints -> [LifeQueuedDeath -> EffectInfo(登记表里查到的类型)]*
//!                -> [QueueDestroyObstacle] -> EffectInfo(ExplosionEffect)
//! ```
//!
//! 死亡那条的 `effect_type` **不是** `DeathEffect` 常量：它是这名实体出生时登记在
//! [`Match::entity_effects`] 里的那一项（`DeathEffect` / `SparkEffect` / `AshEffect`），
//! **查不到就整条不发**。登记点见 `graphwar_entity_effect_manager` §6。
//!
//! 与 `graphwar_shot_calculator::settle::events` 的区别：这里直接产出**协议报文文本**（带 tick），
//! 可以直接写进 socket。
//!
//! ## 接线（`docs/117-server-wiring.md`）
//!
//! 2026-11 之前，"谁开火"由**调用方**给 `soldier_id`，`graphwar_function_evolutionator` 的进化**没有调用点**，
//! 于是 `docs/98`/`docs/109` 的规则"已实现并可测"却"端到端没走"。现在：
//!
//! ```text
//! Match::begin_next_turn(player_id, timed_out, now_ms, time_mode)
//!   ① graphwar_turn_manager::TurnManager::begin_turn  -> TurnDecision（三态）
//!   ② 只为判出来的 soldier_id 调 graphwar_function_evolutionator::SoldierEvolver::evolve_soldier（25 s 预算）
//!   ③ decision.broadcast() == Some((p, s)) 才发报文；Skip 时 messages 为空
//! ```
//!
//! ## AI 说话：`token → 文本 → FunctionInfo`（`docs/127-ai-speaks.md`）
//!
//! 2026-11 之前，`graphwar_function_evolutionator` 的产物是 token，而 `token → 文本`（`0x4ec160`）没有调用点，
//! 于是 AI"会思考、不会说话"。现在 `math_function::to_text`（`docs/119`，1032/1032 对拍）
//! 就是那个缺口，接线后一个 AI 回合里有**两条** `FunctionInfo`，形态各自照真实抓包
//! （`docs/127` §2 的原始字节流帧号）：
//!
//! ```text
//! TurnInfo{p,s} -> EndOfTurnInfo -> GameStateInfo(WaitingForFunctions)
//! FunctionInfo{owner_id: s, function: <AI 文本>, corrected_function: null}   ← 提交（帧 135/158/200）
//! ……客户端 FunctionFireRequest……
//! GameStateInfo(CalculatingResults)
//! FunctionInfo{owner_id: s, function: <AI 文本>, corrected_function: "f(x) ± c"}  ← 修正（帧 143/161/203）
//! FunctionPoints{owner_id: s, …}
//! ```
//!
//! `owner_id` 一律是 **`soldier_id`**（`AGENTS.md` 硬事实；抓包里 `FunctionInfo.owner_id`
//! 与同一回合的 `FunctionPoints.owner_id` 相同，都不是 `player_id`）。
//! 修正版**只**在开火那一刻发（`docs/43` 的既有顺序不改）。
//! 修正文本的运算符**带符号**（`c >= 0` 写 `" + "`、`c < 0` 写 `" - "`；抓包帧 143/182/203），
//! 由 `graphwar_shot_calculator::corrected_text` 复用 `correction_text` 产出（`docs/127` §5 第 1 条，已修）。
//!
//! ## 与实时房间的分工
//!
//! 离线驱动可直接提交一批采样点和超时标记。原版 `0x477bc0` 的数据布局、
//! Tick 订阅及 `0x470eb0` → `0x3c2bc0` → `0x472470` 的实时调用链见
//! [`crate::graphwar_game_state_manager`]。顺序和同时回合均有原版房间对拍。
```

## Item & Inline Reverse-Engineering Comments

### `L85` — type Match = OfflineMatch

```rust
/// 离线回放和命令行模拟使用的完整对局。实时容器第 7 槽单独存放原版 296 B 状态。
```

### `L92` — `struct OfflineMatch`

```rust
/// tick 基准：`(基准 tick, 基准毫秒)`
```

### `L94` — `struct OfflineMatch`

```rust
/// 障碍光栅化后的掩膜（决定弹道停点）
```

### `L96` — `struct OfflineMatch`

```rust
/// 已经用掉的效果 id（抓包里从 236 开始递增）
```

### `L98` — `struct OfflineMatch`

```rust
/// 实体（士兵 **和** 靶子）→ 队伍（用于判定"某队全灭"）。
```

### `L100` — `struct OfflineMatch`

```rust
/// 对局的队伍编号。回放用两队，即使结算前其中一队已全部离开。
```

### `L102–L105` — `struct OfflineMatch`

```rust
/// **靶子表**：`id -> alive`。靶子在真值里就是 `Team2` 的普通实体，**没有**独立规则
/// （`docs/150`：127/127 份回放里靶子都有 `TargetInfo` + `TeamInfo{Team2}`，
/// 且**都没有** `SoldierInfo`；造靶子的 `0x46f310` 的 `team` 是**入参**）。
/// ⇒ 它和士兵一样进 [`Match::team_has_survivor`]，走**同一条**"某队全灭"规则。
```

### `L107–L108` — `struct OfflineMatch`

```rust
/// 回合上限：`Some(n)` = 原版发过 `TurnLimitInfo{turn_limit: n}`（构造点 `0x472400`）；
/// `None` = 原版**根本不发**这条事件（`docs/123` §5.1 #4：无上限是"不发"，不是发 0）。
```

### `L110` — `struct OfflineMatch`

```rust
/// 已完成的回合数（`TurnCountInfo.turn_count`）。
```

### `L112` — `struct OfflineMatch`

```rust
/// 当前回合的起始 tick 与时间模式。
```

### `L115–L138` — `struct OfflineMatch`

```rust
/// **本局的函数模式**：`NormalFunction`（`y = f(x)`）或 `DiffEqFunction`（`dy/dx = f(x,y)`）。
///
/// 这是**开火路径**读的那个字节（`docs/06-verification.md` (6-33)，`观测` + 逐指令）：
///
/// ```text
/// 0x471791  call 0x46e140            ; 模块容器按 key 取"本局设置"那个模块
/// 0x4717b8  movzbl 0x32(%rax),%r14d  ; ★ 模块 +0x32 = function_mode（2 态）
/// 0x471806  mov %r14b,0x81(%rsp)     ; → 结算 config+0x39
/// 0x471825  call *0x9bacb0           ; = 0x3c2bc0 calculate_shot_results
/// 0x3c2d18  movzbl 0x39(%rax),%eax   ; 结算函数读回 config+0x39
/// 0x3c3091  movzbl 0x198(%rsp),%ecx  ; ★ 作为采样器第 7 实参（%ecx）传下去
/// 0x3c30c1  call *0x9bac98           ; = 0x3c2530 弦长采样器
/// 0x3c25f5  test %r15b,%r15b / 0x3c25f8 je 0x3c2923   ; 0 ⇒ Normal 分支，非 0 ⇒ RK4 分支
/// ```
///
/// 写入者是 `FunctionModeInfo`(46) 的分支 `0x3e2b1b`（`mov BYTE PTR [r15+0x32],bpl`）——
/// 也就是说**模式是"本局设置"里的一个字节，由 46 号事件落值，开火时现读**，
/// 不是开火时的入参，也不是函数的性质（`docs/06-verification.md` (6-33.2)）。
///
/// 极性：`0 = NormalFunction`、`非 0 = DiffEqFunction`（`docs/07` §5.2 的枚举判别值，
/// 与图标索引 `fx_option`/`dx_dy_option` = 0/1 一致）。
///
/// `RoomState::function_mode` 是同一个值的**线上视图**（`FunctionModeInfo` 的字符串），
/// 两者由 [`Match::new`] 与 [`Match::set_function_mode`] 保持同步。
```

### `L140–L142` — `struct OfflineMatch`

```rust
/// Original ObstacleManager schedule: exact tick -> ordered circles.
/// Calculation uses its own scratch mask; the live mask changes only when
/// this tick's bucket is consumed.
```

### `L144–L145` — `struct OfflineMatch`

```rust
/// Current execution's scheduled end-turn bucket, exposed to transport drivers.
/// Original GSM keeps callbacks in its tick-keyed map; only one batch is active here.
```

### `L148–L149` — `struct OfflineMatch`

```rust
// ---- 接线层：射手轮转 + 按士兵的 AI 进化（`docs/109` §6.1 说的"还没接线"）----
/// 玩家 → `{队伍, Vec<soldier_id>, 游标}`（`docs/98` §1.1 的 `0x28` 步长表）。
```

### `L151` — `struct OfflineMatch`

```rust
/// 每个士兵一个函数槽（`docs/98` §3.1：一士兵一格，开局全空）。
```

### `L153–L156` — `struct OfflineMatch`

```rust
/// 生命状态表（`life_manager` 的 Rust 形态）：轮转据此判活（`0x463fb6` → `0x454950`）。
///
/// 与 `self.soldiers`（场上活着的 `Target`）**分工不同**：这张表记得"死过"，
/// 于是死掉的士兵返回 `0`（死）而不是 `2`（查不到）。
```

### `L158` — `struct OfflineMatch`

```rust
/// AI 参数与预算（难度档 `docs/67`；预算 `docs/93`）。
```

### `L160–L161` — `struct OfflineMatch`

```rust
/// 进化用的随机流。**确定性**：同一 seed ⇒ 同一串（`docs/47` §6：真游戏的 AI
/// 消费主流，这里给一条独立的、可复现的流）。
```

### `L163` — `struct OfflineMatch`

```rust
/// 与电脑玩家管理器共享士兵记忆的更新规则。首次只留胜者，第二次起保存种群。
```

### `L165–L166` — `struct OfflineMatch`

```rust
/// 哪些 `player_id` 是**电脑玩家**（`computer_player_manager` 的那张表）：
/// 只有它们的回合才跑 AI 进化。人类玩家走同一条 `TurnInfo` 路径，但不进化。
```

### `L168–L169` — `struct OfflineMatch`

```rust
/// 已经跑过的进化次数。**可观测副作用**：端到端测试用它断言"AI 真的为这个士兵
/// 进化过"（进化的产物是 token，暂时上不了线，见 `docs/117` §4）。
```

### `L171–L176` — `struct OfflineMatch`

```rust
/// **实体特效登记表**（原版 `GraphwarEntityEffectManager` 的那张 `HashMap<u32, u8>`）。
///
/// 死亡结算**照抄**这张表：查到了就发那条 `EffectInfo(ty)`，查不到就**一条都不发**
/// （arm64 `0x4a8c38` 分支）。所以 `AshEffect` 与 `DeathEffect` 的分界在**登记**时，
/// 见 `graphwar_entity_effect_manager` §6 的 6 个写入点与
/// [`Match::note_skin_graphics`]。
```

### `L178` — `struct OfflineMatch`

```rust
/// 离线事件计数器。实时管理器的 7 条订阅由共享派发器持有。
```

### `L182–L196` — fn drain_due_destroy(

```rust
/// 把**到期**（`到期 tick <= now_tick`）的 `DestroyObstacle` 从待删队列里取出来。
///
/// # 为什么是一个自由函数（T72 归一，不是原版边界）
///
/// 原版 `handle_tick`（`0x470840`）里这一段是 `Match` 的内联逻辑；我方把它写成
/// [`Match::tick`]。但 `_scaffold/diffconv.rs` 的 `ConvPredictor`（第三轴 `batch_conv`
/// 的对拍器）里**还有一份逐字符相同的拷贝**（台账 C 档 `diffconv::tick`）。
/// 真值只该有一份 ⇒ 队列扫描规则收在这里，`Match::tick` 与
/// `ConvPredictor::tick` 都调它，谁都不再自带第二份。
///
/// Exact-tick bucket consumption for queued obstacle destructions.
///
/// The original removes only `pending[now_tick]`, then rasterizes each queued
/// hole onto the live obstacle mask and emits `DestroyObstacle`.
/// Both `Match::tick` and `ConvPredictor::tick` share this helper.
```

### `L214–L216` — fn function_activation_tick(execution_tick: u32) -> u32

```rust
/// Inline execute_results timing arithmetic: `A = wrapping_u32(T + 60)`.
///
/// Verified across Linux, Android arm64, and Windows 2.0.60 (`fixtures/windows_execution_timing_truth.json`).
```

### `L221–L224` — fn indexed_result_tick(execution_tick: u32, index_or_count: usize) -> u32

```rust
/// Inline execute_results timing arithmetic: `T + 60 + floor((index_or_count as u32) / 30)`.
///
/// Used for death tick `D` (0-based hit sample index), hole tick `H` (0-based stop index),
/// and explosion tick `E` (retained point count `L`). Truncates to `u32` before unsigned division.
```

### `L229–L232` — fn execution_end_tick(execution_tick: u32, outcomes: &[ShotOutcome]) -> u32

```rust
/// Scheduled end-turn tick `F = max_u32(T + 1, max_i(T + 120 + floor((L_i as u32) / 30)))`.
///
/// Uses unsigned `max` after wrapping each addition. A present empty `Vec` contributes
/// `T + 120`; no result `Vec`s leave the seed `T + 1`.
```

### `L243–L244` — enum PopScope

```rust
/// 独立对局工具使用的种群缓存策略。原版按玩家查找，再按士兵取旧种群
/// （`0x479520`，见 `tools/computer_player_oracle.py`）。玩家共享只用于实验。
```

### `L247` — `enum PopScope`

```rust
/// 每个士兵一份种群（键 = `soldier_id`）。
```

### `L250` — `enum PopScope`

```rust
/// 每个玩家一份种群（键 = `player_id`），同一玩家的士兵共用。
```

### `L254–L260` — struct AiConfig

```rust
/// AI 接线配置。默认 = 真游戏口径（25 s 预算 + 难度 1）。
///
/// * `level`：难度档 1..=6（`docs/67` 的六档参数）。**默认 1 是重建版的取值**——
///   真游戏里难度是房主设置，我们的 `RoomState` 没有这个字段（`docs/117` §6）；
/// * `mode` 显式指定搜索模式。原版按模式字节分派，普通模式 0，微分方程 1。
/// * `budget_secs`：`Some(25.0)` = 真游戏的墙钟上限（`0x51b7cf` `cmp $0x19`，
///   `docs/93`）；`None` = 不限时，测试用（保证可复现）。
```

### `L274` — `impl Default for AiConfig > fn default() -> Self`

```rust
// 真游戏的 25 s（`docs/93`）：**这一条就是"预算实际生效"的接线点**。
```

### `L281` — struct TurnStart

```rust
/// 本回合"轮到谁"的接线结果。
```

### `L284` — `struct TurnStart`

```rust
/// 轮转判决（三态：`Announce{id}` / `Announce{0}` / `Skip`，`docs/109` §2.2）。
```

### `L286` — `struct TurnStart`

```rust
/// 要广播的报文。`Skip` 时为空；`Announce{0}` 时是 `TurnInfo{p,0}` 那三条。
```

### `L288–L289` — `struct TurnStart`

```rust
/// AI 为该士兵跑的进化结果。被跳过 / `soldier_id == 0` / 该玩家不是电脑玩家 /
/// 射手不在场上时都是 `None`。
```

### `L293–L296` — const DESTROY_DELAY_TICKS: i64 = 165

```rust
/// Legacy diagnostic observation retained for source compatibility only (unused in production).
///
/// Per C-02 closure, all three platforms schedule exact `H = wrapping_u32(T + 60 + floor(Istop / 30))`
/// with zero fixed delay.
```

### `L299–L303` — fn hole_point(

```rust
/// Historical diagnostic re-evaluation of the printed function at the stop x.
///
/// Retained only for explicit legacy s1..s6 hypotheses and existing unit tests.
/// Production `execute_results` and `SampleInterleaved` use raw sampled `out.stop`
/// directly on all three platforms (no printed-function re-evaluation).
```

### `L319–L321` — `fn hole_point(`

```rust
// 原版发出去的修正文本 = `to_text(parse(function))` + 带符号常量的 3 位小数后缀。
// `to_text` 原样保留输入文本，唯一的改动是**补齐没闭合的括号**（11 条，实测），
// 所以这里先补括号再接后缀（与 `_scaffold::diffconv::corrected_function` 同一条规则）。
```

### `L341–L342` — `fn hole_point(`

```rust
// 客户端拿**印出来的**文本重算爆炸点：`x = ±end_x`，
// 修正文本写在射手自己的坐标系里，`flip` 的射手要把 x 取反再代。
```

### `L352–L354`

```rust
// ---------------------------------------------------------------------------
// 修正文本：补齐括号 / 去掉多余右括号（`docs/06-verification.md` (6-29)）
// ---------------------------------------------------------------------------
```

### `L356–L369` — fn balanced_texts(text: &str) -> (String, String)

```rust
/// 括号平衡：返回 `(真值发出的串, 我方采样器能吃的串)`。
///
/// **为什么要有两个串**（`docs/06-verification.md` (6-29)，4 批种类序列由对变错的根因）：
///
/// * 真值的修正文本 = `原文 + ")"×缺 + " ± c.ddd"`（回放 `corrected_function` 逐字节核对，
///   `docs/142` §2.2 的 739/739）—— 只**补**括号，从不删。所以**发出去的**必须是它。
/// * 但我方 `math_function::parse` 遇到**没有配对**的 `)` 时会**就地截断**（`expr()` 直接返
///   回已建好的子树，后面的记号全丢）。真解析器不截断：`1782675382#0` 的原文
///   `14/(1+exp(100*(x-19)^2)))+24/(...)` 用"去掉多余 `)` + 补 `")`"的文本采样，端点
///   `(-24.99612783676475, -4.323)` 与回放 `EffectInfo(Explosion)` **逐位相同**。
///   而若照原文采样，`+24/(...)` **和追加的修正常数**一起被丢掉 —— 曲线不经过 `(x0,y0)`
///   （`|y0 − f(x0)| ≈ 4.3 ≫ step 0.01`），采样器第一步就收敛不了，弹道退化成 1 个点。
///
/// 所以：**采样**用"补齐 + 去掉多余 `)`"的串，**报文**用"只补齐"的串。
```

### `L384` — `fn balanced_texts(text: &str) -> (String, String)`

```rust
// depth == 0 ⇒ 这条 `)` 没有配对：真解析器当噪声跳过去，我方 parse 会截断。
```

### `L398–L411` — fn corrected_function_text(

```rust
/// 真值**发出去**的 `corrected_function`：`原文 + ")"×缺 + " ± c.ddd"`。
///
/// `c` 由**补完括号的树**算（真解析器看的就是整条表达式，不会被多余的 `)` 截断）。
///
/// ⚠️ **别把 `x0` 挪 1 ulp 来"修" `C` 桶**（试过，已否）。`docs/06-verification.md` (6-42)：
/// 真值那个 `calculate_function_offset_str`（x86-64 `0x3c5f70`）就是
/// `y0 − f(flip ? −x0 : x0)`，把它在 unicorn 里按**报文里的 `start_x`** 调一遍，
/// 输出与我们这里**逐字节相同**（含 `C` 桶那 14 批）。所以少的东西不在这一步，
/// 而在**调用方传进来的那个 Point**：那 14 批的 `c` 只有把 point.x 挪 1 ulp
/// 向零才复现得出来，可是另有 7 批（`c` 巨大、对 x 同样敏感 1 ulp 的）证明
/// 那些批的 point.x **就是** `start_x`。⇒ 两条 x 生产路径之差按发而异，
/// 不能写成 `f(x0)` 这样的规则；硬写会在 12 批上赚、在 7 批上赔（实测 647→652，
/// `C` 14→7 但多出 7 个新不符）。缺的证据：喂给 `0x3c5f70` 的那个 Point 的生产者
/// （该函数的调用点是**指针派发**，`.text` 里没有 `call rel32` 指向它）。
```

### `L426–L427` — fn sampling_function_text(

```rust
/// **采样器**吃的修正文本：与 [`corrected_function_text`] 同一条规则，但把多余的 `)`
/// 去掉（理由见 [`balanced_texts`] 的文档）。
```

### `L442–L444`

```rust
// ---------------------------------------------------------------------------
// 函数模式：`FunctionModeInfo`(46) → 采样模式（`docs/06-verification.md` (6-33)）
// ---------------------------------------------------------------------------
```

### `L446–L450` — fn function_mode_of(wire: &str) -> FunctionMode

```rust
/// `FunctionModeInfo.function_mode` 的线上字符串 → [`FunctionMode`]。
///
/// 取值集合已穷举（`docs/07` §5.2：`NormalFunction` / `DiffEqFunction`，两个变体），
/// 所以"认不出来的字符串"**不该出现**；这里按 `docs/136` §3 的老口径兜底成
/// `NormalFunction`，并把这一点写在这里而不是散在调用方。
```

### `L459–L460` — fn sampling_mode(function_mode: FunctionMode) -> Mode

```rust
/// [`FunctionMode`] → 采样器的 [`Mode`]（两个枚举是**同一件事的两层**：
/// 前者是线上/设置里的 2 态字节，后者是采样器的算法分支）。
```

### `L468–L479` — fn corrected_function_text_mode(

```rust
/// **模式感知**的 `corrected_function`（真值**发出去**的那一串）。
///
/// * `Mode::Normal`：就是 [`corrected_function_text`]（补括号 + `" ± c.ddd"`）；
/// * `Mode::Ode`（微分方程局）：**原文照发**，不加修正常数、**连补括号都不做**。
///
///   两条证据（都是观测）：
///   1. 回放实测 **550 / 550 条** `corrected_function == function`（`docs/142` §3）；
///   2. 语料里有 **2 批** DiffEq 函数**括号不平衡**（`1782760485` #0 缺 16 个 `)`、
///      `1783013297` #0 缺 3 个），回放的 `corrected_function` 与原文**逐字节相同**、
///      **没有**补任何 `)`。⇒ 微分方程局里"修正文本"这一步整个被跳过（不重新
///      `to_text`），所以连补括号这个副产物也不出现。
///      （先按"补括号与模式无关"实现时，正是这 2 批报 `C` 类不一致，改回原文即命中。）
```

### `L493–L497` — fn sampling_function_text_mode(

```rust
/// **模式感知**的采样串（见 [`sampling_function_text`] 与
/// [`corrected_function_text_mode`] 的两条规则）。
///
/// `Ode` 局采样**原文**（与发出去的那串是同一个）：修正文本这一步不执行，
/// 采样器直接吃玩家写的函数原文（`dy/dx = f(x, y)` 的右侧）。
```

### `L511–L513`

```rust
// ---------------------------------------------------------------------------
// 同时回合制：一发的提交（收集阶段的产物）
// ---------------------------------------------------------------------------
```

### `L515–L519` — struct Submission<'a>

```rust
/// 一名玩家在**本回合**提交的那一发（`docs/141` §1 的收集阶段产出）。
///
/// 为什么要有这个类型：`SequentialTurns` 一回合只有一发，`Match::fire` 用一个
/// 函数签名就够了；`SimultaneousTurns` 一回合是 **N 发一个事务**（130 个真回放批，
/// 2~8 发），报文按类型分组而不是"一发一个完整窗口"，所以必须先把提交攒起来再结算。
```

### `L522` — `struct Submission<'a>`

```rust
/// 开火的实体（士兵 id）。
```

### `L524` — `struct Submission<'a>`

```rust
/// **未修正**的函数原文。
```

### `L526` — `struct Submission<'a>`

```rust
/// 起点（士兵站位）。
```

### `L529` — `struct Submission<'a>`

```rust
/// 朝向：由队伍决定（`graphwar_turn_manager::Team::flip`，`docs/105`）。
```

### `L533–L552`

```rust
// ---------------------------------------------------------------------------
// 批内结算顺序：把它当成一个**假设**，做成可切换策略（`dispatch/65`，`docs/06-verification.md` (6-39)）
// ---------------------------------------------------------------------------
//
// 真值里同一批的几何**不是**一次算完的（`docs/06-verification.md` (6-34)）：
//
// * 同批各发的爆炸时刻互不相同 —— `EffectInfo.start_tick` 在 `1794158991` 批#1 里是
//   `258`=25205 < `249`=25245 < `255`=25309（批起点 25056）；
// * **更早爆炸那几发挖的洞，对后面解算的几发可见**：只把 `249`/`258` 的洞放进掩膜，
//   owner 255 的停点就**逐位等于**回放（§34.4 的单变量实验）；
// * 可见性阶梯（§34.5，89 发）：整批共用批开始掩膜 60/63 → 按**报文序**给洞（`prefix`）
//   61/63 → 按**爆炸先后**给洞（`arrival`）62/63。⇒ **报文顺序 ≠ 结算顺序**。
//
// ⚠ 但"结算顺序 = 爆炸时刻"这条**没有被直证**：§34.5 读法 ③ 里 `same` 与 `arrival`
// 在这 89 发上打平（缺一条"晚爆炸的洞不挡早爆炸的发"的样本）。所以这里**不写死**
// 任何一种顺序，而是做成策略：一次扫出 `策略 × 轴` 的矩阵（`dispatch/65` §8），
// 再按结果定默认值 [`DEFAULT_SETTLE_ORDER`]。
//
// 原版**没有**这个开关：`GW2_SETTLE_ORDER` 只是对拍/扫描用的（不设 = 默认档），
// 与 `examples/batch_cross_probe.rs` 的 `--mask-mode` 同一个性质。
```

### `L554–L570` — enum SettleOrder

```rust
/// 批内结算顺序策略（`dispatch/65`；矩阵与判决见 `docs/06-verification.md` (6-39)）。
///
/// 每一档 = **批内解算顺序** × **洞对后续几发的可见性**：
///
/// | 档 | 批内顺序 | 洞可见 | 出处 |
/// |---|---|---|---|
/// | [`SettleOrder::S1Message`] | 报文序（`FunctionPoints` 序） | 否（整批共用批开始掩膜） | 旧行为（基线） |
/// | [`SettleOrder::S2ArrivalFlat`] | 到达序（到停点弧长升序） | 否 | **控制项**：只换序、不挖洞 |
/// | [`SettleOrder::S3ArrivalHoles`] | 到达序（到停点弧长升序） | **是** | `dispatch/55` 提的那条改法 |
/// | [`SettleOrder::S4TickHoles`] | 到达 tick 序（整数 tick；同 tick 按报文序） | 是 | 55 号的"按 `start_tick` 序" |
/// | [`SettleOrder::S5OwnerHoles`] | owner id 升序 | 是 | 反例（把顺序换成别的全序） |
/// | [`SettleOrder::S6MessageHoles`] | 报文序 | 是 | 55 号的 `prefix` 档（**控制项**） |
///
/// 为什么"到达序"= **到停点的弧长升序**：同一批的弹丸 `active_tick` 相同、速度相同
/// （`docs/141` §2），所以"谁先到"⇔"谁的弧长更短"（[`crate::graphwar_shot_calculator::settle::Hit::arc`]
/// 用的就是这条）。**不需要**先知道速度本身 —— 只有 S4 的取整分桶用到
/// [`PROJECTILE_UNITS_PER_TICK`]。
```

### `L573` — `enum SettleOrder`

```rust
/// S1 报文序 + 批开始掩膜（旧行为）。
```

### `L575` — `enum SettleOrder`

```rust
/// S2 到达序 + 批开始掩膜（只换序，不挖洞）。
```

### `L577` — `enum SettleOrder`

```rust
/// S3 **到达序 + 逐发挖洞**（`dispatch/55` 的方案）。
```

### `L579` — `enum SettleOrder`

```rust
/// S4 到达 tick 序 + 逐发挖洞。
```

### `L581` — `enum SettleOrder`

```rust
/// S5 owner id 序 + 逐发挖洞。
```

### `L583` — `enum SettleOrder`

```rust
/// S6 报文序 + 逐发挖洞（55 号的 `prefix`）。
```

### `L585–L586` — `enum SettleOrder`

```rust
/// Original three-platform loop: outer sample index `I`, inner current-turn function order.
/// Scratch holes affect subsequent functions at the same sample index.
```

### `L590–L594` — const PROJECTILE_UNITS_PER_TICK: f64 = 0.29

```rust
/// 弹丸速度（棋盘单位 / tick）。
///
/// **推断**：`graphwar_shot_calculator::settle` 的"≈0.29 单位/tick"（与 `docs/141` §2
/// "同一回合所有弹丸 `active_tick` 相同"配套）。**没有**反汇编或报文侧的直证。
/// 它只影响 S4 的**取整分桶**（同 tick 内怎么排），不影响 S1–S3/S5/S6。
```

### `L597–L599` — const DEFAULT_SETTLE_ORDER: SettleOrder = SettleOrder::SampleInterleaved

```rust
/// Production default settlement order: outer sample index `I`, inner function order
/// (`SampleInterleaved`), matching Linux, Android arm64, and Windows 2.0.60 binaries.
/// Explicit `s1`..`s6` remain selectable for historical diagnostic matrices.
```

### `L603` — const ALL: [SettleOrder; 6] = [
- Scope: `impl SettleOrder`

```rust
/// Historical six-hypothesis matrix; recovered production order is separate.
```

### `L613` — fn name(self) -> &'static str
- Scope: `impl SettleOrder`

```rust
/// 环境变量/报告里用的短名（`sample` 或历史 `s1`…`s6`）。
```

### `L626` — fn parse(s: &str) -> Option<SettleOrder>
- Scope: `impl SettleOrder`

```rust
/// 短名 → 档（不认识的返回 `None`，由调用方决定怎么报）。
```

### `L635–L637` — fn digs_holes(self) -> bool
- Scope: `impl SettleOrder`

```rust
/// 这一档是否**逐发挖洞**（解完一发就把它的洞写进本批的工作掩膜）。
///
/// S1/S2 不挖：洞仍由 [`Match::execute_results`] ③ 在整批结算完之后落地（旧行为）。
```

### `L649` — fn permutation(
- Scope: `impl SettleOrder`

```rust
/// 批内解算顺序（`shots` 下标的一个排列）。见 [`Match::fire_functions`] 的 ③ 段。
```

### `L658` — `impl SettleOrder > fn permutation(`

```rust
// 报文序 = 调用方给的顺序，原样不动
```

### `L690–L693` — fn arc_to_stop(points: &[(f64, f64)], stop: (f64, f64)) -> f64

```rust
/// 一发从起点量到 `stop` 的**弧长**（弹丸走过的距离）—— 也就是"到达时刻"的排序键。
///
/// `stop` 一定落在点列里（[`resolve_points_owned`] 只从点列里取值），所以按位相等即可定位；
/// 万一不在（点列为空这种边界），退化成整条点列的弧长：**只影响排序键，不影响几何**。
```

### `L707–L741` — fn settle_in_order_with_holes(

```rust
/// **S3 的第二遍（到达序 + 逐发挖洞）—— 内核与收敛层共用的唯一实现。**
///
/// 输入是"第一遍用**批开始掩膜**解出来的结果"：
///
/// * `mask`：批开始那一刻的掩膜（只读；工作副本在函数里拷）；
/// * `shots` / `points` / `outcomes`：**报文序**的提交、点列、第一遍结果；
/// * `outcomes` 被就地替换成第二遍的结果（只有真的走到第二遍时才会改）。
///
/// 做的事就是 `dispatch/55` 提、`dispatch/65` 落地的那一步（`docs/06-verification.md` (6-39)）：按
/// [`SettleOrder::permutation`] 的批内顺序**逐发重解**，每解完一发就把它挖的洞写进
/// 本批的工作掩膜 ⇒ **后解的那几发看得见前面的洞**。报文侧的对应语义是 §34.5 的三档
/// （整批共用掩膜 60/63、报文序给洞 `prefix` 61/63、到达序给洞 `arrival` 62/63）。
///
/// ## 为什么单独立成函数（2026-11-09，`docs/06-verification.md` (6-42)）
///
/// 收敛层 `_scaffold::diffconv::ConvPredictor::fire_batch` 是同一套结算流程的**第二份
/// 驱动**（`batch_conv` 轴），它**不经过 `Match`**（§39.2 读法 3：`GW2_SETTLE_ORDER`
/// 六档在那条轴上曾经逐字节相同，就是因为这段代码只存在于本文件里）。65 号把顺序语义
/// 落进内核时没动它 ⇒ 两层口径分叉（§39.7 第 4 条）。现在两边调**这同一个**函数：
/// 同构是**构造出来的**，不是两份代码各写一遍"看起来一样"。
///
/// 两边只要有一处不同就是 bug，而且 `tests/diffconv_parity.rs` / `examples/diffconv_parity`
/// 会把它变成一条**逐位**的红 —— 那条对拍比的是 `points` / `stop` / `blocked` /
/// `killed` / `hits` / 修正文本，两个驱动器各算一遍。
///
/// ## 两条口径（别改错）
///
/// 1. **工作掩膜必须是 `mask` 的拷贝**，不能直接写调用方的 `self.mask`：
///    `plane::rasterize` 的抗锯齿环是**与旧值混合**（`blend_ring`），同一个洞画两遍与
///    画一遍**不等**；而 [`Match::execute_results`] ③（收敛层 ⑤）之后还会再画一遍。
///    直接写 `self.mask` 就会改动后续批的掩膜，把"同批可见性"这一个变量和"跨批状态"
///    混在一起。拷一份 = 只动本批。
/// 2. **单发批（`shots.len() < 2`）与 S1/S2 档一律不改任何东西**：任何顺序都退化成
///    报文序，且没有洞要提前挖 ⇒ 与旧行为**逐位相同**（`Match::fire` 因此不可能被
///    这一改动影响；`ConvPredictor::fire` = `N = 1` 的 `fire_batch`，同理）。
```

### `L772–L774` — `fn settle_in_order_with_holes(`

```rust
// 位置 / 半径 / 填充值与 [`Match::execute_results`] ③ **同一条规则**
// （挖洞点 = 爆炸点，[`hole_point`]）：洞心由**重解后**的停点算 ——
// 这正是"前面挖的洞改变了后面那一发的停点，于是后面那一发挖在别处"。
```

### `L789–L793` — fn settle_order() -> SettleOrder

```rust
/// 当前策略：`GW2_SETTLE_ORDER=s1…s6` 覆盖 [`DEFAULT_SETTLE_ORDER`]。
///
/// 值不认识时**退回默认档并警告一次**（不是静默忽略）：这个开关是给扫描器用的，
/// 拼错一个字母就会让整张矩阵看起来"改了什么都没生效"——"改了但没生效"是这个项目
/// 反复踩过的坑（`AGENTS.md`），这里用一条 `eprintln!` 把它变成可见的。
```

### `L813–L815`

```rust
// ---------------------------------------------------------------------------
// 玩家加入：`PlayerInfo`（补 `docs/33` §4 的缺口；接线与文档见 `docs/139`）
// ---------------------------------------------------------------------------
```

### `L817–L826` — fn player_info_message(player_id: i64, connection_id: i64) -> String

```rust
/// `PlayerInfo{player_id, connection_id}` 的报文文本。
///
/// **形状是抓包原文**（两个字段、蛇形键名、判别名不上线，`docs/96` §4）：
/// `fixtures/protocol.jsonl:13` 与 `fixtures/protocol_match.jsonl:36–37` 都是
/// `{"PlayerInfo":{"player_id":229,"connection_id":228}}`。
///
/// 为什么需要它：真客户端靠这条消息知道"**我是哪个 player_id**"。没有它，客户端只能
/// 退化成"按 `TurnInfo` 里的玩家假定"（`docs/134` §7.1 记的就是这个缺口）。
/// 本函数只负责**报文文本**，什么时候发由 `graphwar_game_server::serve` 决定（收到
/// `NewPlayerRequest` 时回一条）。
```

### `L834` — enum EndingReason

```rust
/// 一局为什么结束（真值 `0x4759f0` 的两个结束入口）。
```

### `L837` — `enum EndingReason`

```rust
/// 某队没有存活实体了（`0x475a80` / `0x475a88` 两条 `je END`）。
```

### `L839` — `enum EndingReason`

```rust
/// 回合上限用尽（`0x475a64`–`0x475a7a`）。**独立**于上面那条的第二个入口。
```

### `L843–L849` — struct Ending

```rust
/// 结束判定的结果。
///
/// `winner` 存的是**实体队伍号**（`set_team` 记进去的那个 u8），不是真值
/// `[self+0x11f]` 里的那个**序号字节**。两者只在"队伍号恰好是 0/1"时才同值：
/// 真值那个字节由 `set_state` 的 `EndingGame` 分支算出（0=`Team1`、1=`Team2`、
/// 2=没人），公式已落成 [`crate::turnstate::winner_byte`]（`docs/14` §11.4）。
/// `None` 对应真值的 `2`（两边都没活实体）。
```

### `L857–L867` — fn new(
- Scope: `impl OfflineMatch`

```rust
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`GraphwarGameStateManager::new`（`0x477bc0`，992 字节）
// 我方：`Match::new`。真值在这个函数里还做了 7 次
// `GraphwarEventHandler::subscribe_to_event`（事件名逐条在 `.rodata`：
// `new_connection_event` / `entity_removed_event` / `tick_event` /
// `connection_removed_event` / `function_points_event` /
// `skin_graphics_info_event` / `chat_message_event`），也就是 arm64 上那 7 个
// `subscribe_to_events_event_handler::{{closure}}`）；我们**没有事件总线**，
// 这 7 条订阅现在落在 [`crate::graphwar_game_state_manager::SUBSCRIBED_EVENTS`]
// 与 [`Match::events`]（任务 95 搬过去的那一半），`docs/14` §11.7 的分工表据此更新。
// ─────────────────────────────────────────────────────────────────────
```

### `L878` — `impl OfflineMatch > fn new(`

```rust
// 队伍归属由调用方通过 `set_team` 登记（不预设，否则会误判"0 队全灭"）
```

### `L881–L884` — `impl OfflineMatch > fn new(`

```rust
// 入参 `soldiers` 就是**已经出生的士兵**（原版由 `add_soldier_to_player` 逐个建），
// 所以这里补上那次出生登记：`Match::new` 手里还没有任何 `SkinGraphicsInfo`，
// 走的是"皮肤为空"那条分支 ⇒ 全部登记 `DeathEffect`（§6.1 写点 1）。
// 迟到的 `bot_` 皮肤会把它们改写成 `AshEffect`，见 [`Match::note_skin_graphics`]。
```

### `L893–L894` — `impl OfflineMatch > fn new(`

```rust
// 函数模式从房间设置取（`RoomState::function_mode` 就是 `FunctionModeInfo` 的字符串），
// 与二进制"开火时读设置模块那个字节"同义：初始化读一次，之后由 46 号事件改。
```

### `L909–L910` — `impl OfflineMatch > fn new(`

```rust
// 默认 seed 全 0：**确定性**优先（端到端测试要可复现），
// 需要别的流就用 `with_ai_seed`。
```

### `L916–L917` — `impl OfflineMatch > fn new(`

```rust
// 原版 `new` 在这里做 7 次 `subscribe_to_event`（`0x477c92` … `0x477e96`）；
// 我方把订阅表落进事件层，见 `crate::graphwar_game_state_manager`。
```

### `L922` — fn with_ai(mut self, cfg: AiConfig) -> Self
- Scope: `impl OfflineMatch`

```rust
/// 换掉 AI 配置（难度 / 模式 / 预算 / 种群归属）。
```

### `L928` — fn with_ai_seed(mut self, seed: &[u8; 32]) -> Self
- Scope: `impl OfflineMatch`

```rust
/// 换掉 AI 随机流的种子。**同一 (seed, 消息序列, ai_budget_secs=None) ⇒ 同一局**。
```

### `L934` — fn ai_config(&self) -> AiConfig
- Scope: `impl OfflineMatch`

```rust
/// 当前的 AI 配置（测试用它断言"25 s 预算确实接上了"）。
```

### `L939` — fn function_mode(&self) -> FunctionMode
- Scope: `impl OfflineMatch`

```rust
/// 本局的函数模式保存值（[`Match::function_mode`] 那一段的证据）。
```

### `L944` — fn sampling_mode(&self) -> Mode
- Scope: `impl OfflineMatch`

```rust
/// **开火路径实际用的**采样模式：`Mode::Normal`（`y = f(x)`）或 `Mode::Ode`（RK4）。
```

### `L949` — fn obstacle_mask(&self) -> &[u8]
- Scope: `impl OfflineMatch`

```rust
/// Read-only snapshot of the live obstacle mask (used by timing verification and drivers).
```

### `L954–L962` — fn set_function_mode(&mut self, function_mode: FunctionMode)
- Scope: `impl OfflineMatch`

```rust
/// `FunctionModeInfo`(46) 的落地点：写模式字节（二进制 `0x3e2b1b` 的
/// `mov BYTE PTR [r15+0x32],bpl`）。
///
/// 同时同步 `room.function_mode`（线上视图），两者因此不会分叉：
/// `room.function_mode` 是**报文侧**的字符串，`function_mode` 是**开火侧**的字节。
///
/// 接线层（回放对拍器 / 服务器）收到一条 `FunctionModeInfo` 就该调它一次；
/// 二进制里这个写手是**事件处理器**，不是开火函数——所以模式在一局里可以中途改，
/// 每次开火读的是**当时**的值。
```

### `L965–L970` — `impl OfflineMatch > fn set_function_mode(&mut self, function_mode: FunctionMode)`

```rust
// 线上字符串取**逐位**那张名字表（`MODE_NAME_TABLE[0..2]` =
// `NormalFunction` / `DiffEqFunction`，`.data.rel.ro` 逐条解出），不在这里抄一份。
//
// ⚠ 别换成 `FunctionMode::name()`：crate 里有**两个** `FunctionMode`——
// 本字段用的是 `graphwar_mode_manager` 的那个（"本局设置"，46 号事件的落值对象）；
// `name()`/`icon_path()` 挂在 `graphwar_level_manager::FunctionMode`（关卡数据）上。
```

### `L975` — fn set_function_mode_wire(&mut self, function_mode: &str)
- Scope: `impl OfflineMatch`

```rust
/// 同上，吃线上字符串（`FunctionModeInfo.function_mode`）——给"重放输入流"的接线层用。
```

### `L980` — fn functions(&self) -> &SoldierFunctions
- Scope: `impl OfflineMatch`

```rust
/// 当前的函数槽表（`soldier_id → tokens`）。
```

### `L985` — fn turns(&self) -> &TurnManager
- Scope: `impl OfflineMatch`

```rust
/// 当前的轮转状态。
```

### `L990` — fn life(&self) -> &LifeState
- Scope: `impl OfflineMatch`

```rust
/// 当前的生命状态表。
```

### `L995–L998` — fn ai_population_entries(&self) -> usize
- Scope: `impl OfflineMatch`

```rust
/// 缓存中的记忆条数，包含首次只记录胜者的条目。
///
/// 它是 [`PopScope`] 的可观测后果：按士兵 ⇒ 最多 = 士兵数，按玩家 ⇒ 最多 = 玩家数
/// （`docs/98` §6-A 的两种读法在这里分叉）。
```

### `L1003` — fn set_bot(&mut self, player_id: i64)
- Scope: `impl OfflineMatch`

```rust
/// 把一个玩家登记成**电脑玩家**（它的回合才会跑 AI 进化）。
```

### `L1008` — fn is_bot(&self, player_id: i64) -> bool
- Scope: `impl OfflineMatch`

```rust
/// 这个玩家是不是电脑玩家。
```

### `L1013–L1033` — fn register_player(&mut self, player_id: i64, team: graphwar_turn_manager::Team, soldiers:...
- Scope: `impl OfflineMatch`

```rust
/// 登记一个玩家：队伍 + 它的士兵表。
///
/// **士兵顺序原样入表**，不做排序、不做分组、不做推导：
///
/// * `docs/98` §2 观测到轮转顺序 = `SoldierInfo` 创建顺序，但 §6-C 说没跟到 push 点；
/// * `docs/47` 判定玩家出场顺序不可复现（HashMap 迭代序）。
///
/// ⇒ 这两件事**只能由调用方给**（[`Match::register_player`] 的 `soldiers` 参数与
/// 调用方自己的玩家顺序），本方法不做任何猜测。
///
/// 副作用：每个士兵各开一格空函数槽（`docs/98` §3.1）、登记队伍（供全灭判定）、
/// 初始化为"活着"（`life_manager` 那张表）。
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`request_new_player`（`0x4739c0`）/ `add_soldier_to_player`（`0x474a10`）
// 我方：`Match::register_player` —— 它是这两个原版函数的**接线形态**：
// 原版 `request_new_player` 调 `TeamManager::add_to_team` +
// `ColorManager::add_team_color`（`0x3c17d0` / `0x464d10`，行号锚 282–292）；
// 原版 `add_soldier_to_player` 再调 `TeamManager::get_team` 与三个图形设置
// （`set_hat/face/skin_graphics`，行号锚 503–538）。我们只做队伍 + 函数槽 +
// 生命表这三件事，图形侧在 `graphwar_graphics_manager`（`docs/14` §11.7）。
// ─────────────────────────────────────────────────────────────────────
```

### `L1045–L1068` — fn begin_next_turn(
- Scope: `impl OfflineMatch`

```rust
/// **回合开始的接线入口**：先由轮转定射手 → 再只为它跑一次 AI 进化 → 再拼报文。
///
/// 三态处理（`docs/98` §1.4 / `docs/109` §2.2）由 `TurnDecision::broadcast()` 一个
/// 开关决定，不在这里再分叉：
///
/// | `decision` | 报文 | AI |
/// |---|---|---|
/// | `Announce{id}`, `id != 0` | 发 `TurnInfo{p,id}` + `EndOfTurnInfo` + `GameStateInfo` | 为 `id` 进化 |
/// | `Announce{0}`（全灭） | **仍发** `TurnInfo{p,0}`（`0x463fd0` 观测） | 不跑（没有士兵） |
/// | `Skip{reason}` | **不发** | 不跑 |
///
/// `timed_out` 是**用户口述**的"回合超时 = 跳过该玩家"
/// （`docs/HANDOVER` §7.10 第 2 条，**未独立验证**）——本方法只把它当输入，
/// 传输成 `SkipReason::TurnTimeout`，不替游戏决定"游标推不推进""此时
/// `TurnInfo` 是否已广播"（`docs/109` §2.7 的三件事，仍是**未知**）。
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`queue_end_turn_trigger`（`0x4759f0`）→ `TurnManager::next_turn`（`0x463da0`）
// 我方：`Match::begin_next_turn` / `begin_simultaneous_turn`。
// 原版推进轮转的地方就是 `queue_end_turn_trigger` 里那一次
// `TurnManager::next_turn`（`0x4759f0` 的直接调用表），随后
// `set_state(WaitingForFunctions)` 把 `TurnInfo`/`EndOfTurnInfo`/`GameStateInfo`
// 发出去。我们的三态判决 + AI 进化是**接线层**，原版没有对应函数
// （`docs/117` §4）。
// ─────────────────────────────────────────────────────────────────────
```

### `L1080` — `impl OfflineMatch > fn begin_next_turn(`

```rust
// **先定射手、再进化**——顺序本身是结论的一部分（`docs/98` §0：AI 不选射手）。
```

### `L1091–L1093` — `impl OfflineMatch > fn begin_next_turn(`

```rust
// **AI 说话**：进化刚把这个士兵的槽写过，于是把槽里的 token 写成文本广播。
// 只有**真的进化过**才发 —— 没进化的回合（非电脑玩家 / 被跳过 / 全灭）
// 没有"提交了一个函数"这件事，发一条空 `FunctionInfo` 反而是假消息。
```

### `L1103–L1123` — fn begin_simultaneous_turn(
- Scope: `impl OfflineMatch`

```rust
/// **同时回合制的回合开始**：给每个玩家都定一次射手，并**一次**广播。
///
/// 与 [`Match::begin_next_turn`]（逐玩家轮转、一回合只定一个人）的区别，全部来自
/// 真回放（`观测`，`docs/141` §1，`1793884702` 的每个回合都是这个形状）：
///
/// ```text
/// TurnInfo{player, soldier} × P     ← 每个玩家一条，**同一个 tick**，公告顺序
/// EndOfTurnInfo × 1                 ← 只有一条（不是每人一条）
/// GameStateInfo(WaitingForFunctions) × 1
/// ```
///
/// 返回的两样东西：要广播的报文，以及**每个玩家**的判决 + 进化结果
/// （[`TurnStart`]，**按公告顺序**）。收集阶段的等待名单 = 其中
/// `decision.broadcast()` 给出 `soldier_id != 0` 的那些 `player_id`。
///
/// 那个顺序同时就是结算批里射击者的顺序（`docs/141` §4，130/130 批实测），
/// 所以调用方把它原样交给 [`crate::graphwar_turn_manager::RoundCollection`] 即可。
///
/// 全灭的玩家照样拿到 `TurnInfo{p, 0}`（`0x463fd0` 的观测），但**不在等待名单里**：
/// 他没有士兵可以开火，等他只会把回合卡死。真回放里正是这样（9 条 `TurnInfo`、
/// 8 发结算批）。
```

### `L1141` — `impl OfflineMatch > fn begin_simultaneous_turn(`

```rust
// 与逐玩家路径同序：**先定射手、再进化**（`docs/98` §0）。
```

### `L1153` — `impl OfflineMatch > fn begin_simultaneous_turn(`

```rust
// Skip 的玩家一条报文都没有（`docs/98` §1.4）；Announce（含 soldier 0）都发。
```

### `L1158–L1163` — `impl OfflineMatch > fn begin_simultaneous_turn(`

```rust
// `EndOfTurnInfo` 与 `GameStateInfo` 各**一条**。
//
// ⚠️ `end_of_turn_tick` 在真回放里恒为 **0**（`1793884702` 三回合全是
// `{"end_of_turn_tick":0,"time_mode":"TimerInf"}`），而 `graphwar_tick_handler::end_of_turn_tick_wire`
// 给的是 `start + 时长`。这两个数在 `docs/41` 就没对上过，是**已知分歧**；
// 本函数沿用逐玩家路径的发法（不在这里另造一个数）。
```

### `L1170–L1184` — fn ai_function_text(&self, soldier_id: i64) -> Option<String>
- Scope: `impl OfflineMatch`

```rust
/// 该士兵函数槽里的**文本**：`math_function::to_text`（`0x4ec160`）在本仓库的唯一调用点。    ///
/// 为什么需要它：`graphwar_function_evolutionator` 的产物是 token（[`FunctionSlot::tokens`](crate::graphwar_function_evolutionator::FunctionSlot)），
/// 协议 `FunctionInfo.function` 要的是文本，中间只有这一步（`docs/119`、`docs/127`）。
/// `None` = 这个士兵没有槽（没登记过）。
///
/// ⚠️ 它**不是单射**（`docs/119` §5.3）：π 写成 `3.14`、负常量写成 `neg` 的文本形态、
/// 缺操作数的空位在文本里不存在。这三条都是真二进制行为，不在这里修。
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`handle_function_points`（`0x4758b0`）/ `request_update_function`（`0x475f50`）
// 我方：`Match::ai_function_text` / `ai_submit_info` / `evolve_for_soldier`。
// 原版 `request_update_function` 把提交的原文写进函数表
// （`TurnManager::get_current_turn_soldiers` + `FunctionManager::set_function`，
// 行号锚 635–642）；`handle_function_points` 只做转发（无调用，锚 1129/1135）。
// 我们**不存**提交（收集阶段在 `graphwar_game_server`），这里只有 AI 侧。
// ─────────────────────────────────────────────────────────────────────
```

### `L1189–L1201` — fn ai_submit_info(&self, soldier_id: i64) -> Option<String>
- Scope: `impl OfflineMatch`

```rust
/// AI 这一回合**提交**时要发的那条 `FunctionInfo`（`docs/127` §2.1、§3.1）。
///
/// 形态逐字段照真实抓包（`docs/127` §2 的原始字节流帧 **73–76 / 135 / 158 / 200**）：
///
/// ```text
/// {"FunctionInfo":{"owner_id":233,"function":"abs((abs((-0.57+x))+-4.85))","corrected_function":null}}
/// ```
///
/// * `owner_id` = **soldier_id**（`AGENTS.md` 硬事实；抓包里同回合 `FunctionPoints.owner_id` 相同）；
/// * `corrected_function` = **null** —— 修正版（`f(x) ± c`）不在这一刻发，
///   它由 [`Match::fire`] 夹在 `CalculatingResults` 与 `FunctionPoints` 之间发出（帧 143/161/203）。
///
/// 空槽（开局、还没进化）返回 `function: ""`，与抓包里那条空函数完全同形。
```

### `L1207–L1216` — fn evolve_for_soldier(
- Scope: `impl OfflineMatch`

```rust
/// 只为**一个**士兵跑一次进化，并把结果写进**它自己的**槽（`docs/98` §3）。
///
/// 不选射手（`soldier_id` 由调用方/轮转给定）、不与同玩家的其它士兵共享槽、
/// 每回合重算（`evolve_soldier` 内部覆盖写，`docs/109` §4.2）。
///
/// 以下情况返回 `None`（**不跑**）：
///
/// * `soldier_id == 0`：全灭哨兵，真游戏也没有 `FunctionFire`（`docs/98` §1.4）；
/// * 该玩家不是电脑玩家：`computer_player_manager` 只服务电脑玩家（`docs/98` §4）；
/// * 射手不在场上（已死 / 没登记）：没有局面可评。
```

### `L1227` — `impl OfflineMatch > fn evolve_for_soldier(`

```rust
// 射手的局面（不在场上 ⇒ 没有这一回合的进化）。
```

### `L1242` — `impl OfflineMatch > fn evolve_for_soldier(`

```rust
// 评分上下文借用 mask/soldiers，写回借用 functions/ai_rng —— 拆开借，互不重叠。
```

### `L1246` — `impl OfflineMatch > fn evolve_for_soldier(`

```rust
// Match 使用 1/2，原版评分表使用 0/1，2 在后者表示缺失。
```

### `L1254` — `impl OfflineMatch > fn evolve_for_soldier(`

```rust
// `evaluate` 内部按 `Phase` 覆盖成 0.5 / 0.01，这里只是基值。
```

### `L1259–L1261` — `impl OfflineMatch > fn evolve_for_soldier(`

```rust
// 评分核心的第 4 个参数 + `ctx+8` 那张队列表：
// 命中项是**带符号**的（异队 +1 / 同队 −1，`0x51ae51`/`0x51ae62`），
// 没有这张表就只能把误伤算成命中（旧实现在这里确实算错了，见 `docs/06-verification.md` (6-128)）。
```

### `L1268` — `impl OfflineMatch > fn evolve_for_soldier(`

```rust
// 0x51b82c。空种群直接进入槽循环，每个缺失位置只生成一次父代。
```

### `L1282–L1287` — fn tick_now(&self, now_ms: i64) -> i64
- Scope: `impl OfflineMatch`

```rust
/// 当前时刻的 tick。
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`graphwar_tick_handler` 的换算（不是本模块的函数）
// `tick_now` 属于 tick_handler（`docs/35`）；留在 `Match` 上是因为原版
// `handle_tick`/`fire_functions` 两处都直接读同一个 tick。
// ─────────────────────────────────────────────────────────────────────
```

### `L1292–L1296` — fn set_team(&mut self, soldier_id: i64, team: u8)
- Scope: `impl OfflineMatch`

```rust
/// 登记某名实体（士兵 **或** 靶子）属于哪支队伍。
///
/// 真值里队伍是**实体**的属性，不是"士兵"的属性：造靶子的 `0x46f310` 用
/// `movzx edx,bpl`（它的第 2 个参数）去写 `TeamInfo`，也就是**靶子带队伍**
/// （`docs/150`：127/127 份回放都是 `TeamInfo{Team2}`）。所以靶子也走这张表。
```

### `L1302` — fn restore_replay_teams(&mut self, teams: &std::collections::BTreeMap<i64, String>)
- Scope: `impl OfflineMatch`

```rust
/// 恢复回放的队伍表。离线工具用 Team::id() (1,2)，原版管理器内部用 (0,1)。
```

### `L1319–L1325` — `impl OfflineMatch`

```rust
// ---- 靶子（真值 `graphwar_target_manager.rs` + `life_manager` 的形态）----
//
// `docs/150` 把三件事分开了：
//   ① 靶子**是** `Team2` 的实体（所以打靶关的胜负 = `Team2` 全灭，不是另一条规则）；
//   ② 靶子**不是**士兵（回放里 127/127 个靶子都没有 `SoldierInfo`），
//      所以它不参与射手轮转、不进 `soldiers`（那张表是"能被弹道打死、能开火"的集合）；
//   ③ 存活位在生命表里（靶子有 `LifeInfo`），胜负判定数的正是生命表里的活实体。
```

### `L1327–L1328` — fn load_live_target(&mut self, id: i64, team: u8)
- Scope: `impl OfflineMatch`

```rust
/// 为明确存活的离线靶子初始化身份和生命状态。
/// 实时创建入口为 `graphwar_game_state_manager.rs` 中的 `add_target`（0x46f310）。
```

### `L1337` — fn register_target(&mut self, id: i64, alive: bool)
- Scope: `impl OfflineMatch`

```rust
/// TargetInfo 提供靶子身份。是否计入存活数由生命表决定，缺项时保留缺项。
```

### `L1345–L1350` — `impl OfflineMatch`

```rust
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`handle_graphics_info`（`0x4aa304`，784 字节；订阅表里的处理器入口
// `0x4741a0`）里那次 `set_entity_effect(_, AshEffect)` 循环（`0x4aa410`–`0x4aa47c`）。
// 实时入口在 graphwar_game_state_manager，按所有者查找士兵后发布 tag 56。
// 离线入口 _scaffold/offline_events.rs::note_skin_graphics 只接收单个士兵 ID。
// ─────────────────────────────────────────────────────────────────────
```

### `L1352–L1353` — fn entity_effect_of(&self, id: i64) -> Option<EffectType>
- Scope: `impl OfflineMatch`

```rust
/// 实体特效登记表的投影（测试与对拍器用）：`None` = 这个实体**没有登记**，
/// 死亡时原版一条特效都不发。
```

### `L1358–L1359` — `impl OfflineMatch`

```rust
// 实时房间经各管理器订阅 EntityRemoved。离线对拍的同名入口和字段投影
// 见 _scaffold/offline_events.rs。离场和战斗死亡的处理不同。
```

### `L1361` — fn kill_target(&mut self, id: i64) -> bool
- Scope: `impl OfflineMatch`

```rust
/// 靶子被打死（等价于一条 `LifeInfo{alive:false}`）。返回是否真的从活翻成死。
```

### `L1375–L1378` — fn restore_target(&mut self, id: i64) -> bool
- Scope: `impl OfflineMatch`

```rust
/// 靶子**复原**（等价于一条 `LifeInfo{alive:true}`）。
///
/// 形状是硬约束（`docs/123` §2.2/§4.3）：**只翻 alive 位**，不新建 id、不发
/// `TargetInfo`、不碰掩膜。返回是否真的从死翻成活。
```

### `L1392–L1406` — fn set_all_alive(&mut self)
- Scope: `impl OfflineMatch`

```rust
/// 原版 `GraphwarGameStateManager::set_all_alive`（**`0x470b70`**，832 字节）。
///
/// 真值在这一个函数里调了 **两次** `LifeManager::set_alive`（`0x454b40` ×2），
/// 行号锚 607:105 … 616:26 全在同一个函数体内：两趟循环把两类实体各刷一遍
/// （士兵一趟、靶子一趟；`docs/14` §11.5）。它不发任何报文，只翻存活位。
///
/// 本实现的两趟：
///
/// * 靶子：把 [`Match::targets`] 全部翻回 `true`；
/// * 生命表：把 `Match::life` 里每一个**记得的** id 设回 `true`。
///
/// **已知差异**（不是行为改动，是模型边界）：我们被打死的**士兵**会被
/// [`Match::execute_results`] 从 `self.soldiers` 摘掉（站位丢了），所以这里能复活
/// 的只有靶子和生命表里的状态位，复活不了士兵实体。真值里实体表是独立的
/// `soldier_manager`，`set_alive(true)` 不重建实体，所以那边也一样只翻存活位。
```

### `L1411` — `impl OfflineMatch > fn set_all_alive(&mut self)`

```rust
// `LifeState.alive` 是公开表（`docs/112` §2.1 的形状），这里只读键、再翻状态位。
```

### `L1418` — fn targets_total(&self) -> usize
- Scope: `impl OfflineMatch`

```rust
/// 靶子总数（`graphwar_target_manager` 的那张集合）。
```

### `L1423` — fn targets_alive(&self) -> usize
- Scope: `impl OfflineMatch`

```rust
/// 还活着的靶子数。
```

### `L1428` — fn is_target(&self, id: i64) -> bool
- Scope: `impl OfflineMatch`

```rust
/// 这个 id 是不是靶子。
```

### `L1433–L1453` — fn get_alive_teams(&self) -> (bool, bool)
- Scope: `impl OfflineMatch`

```rust
/// 原版 `GraphwarGameStateManager::get_alive_teams`（**`0x473520`**，640 字节）。
///
/// 返回值就是 `set_state(EndingGame)` 用的那两个位（`0x478133` 的 `test al,1` /
/// `test dl,1`）：`(Team1 有活体, Team2 有活体)`。真值的实现是
///
/// ```text
/// LifeManager::get_all_entities   (0x453c60)  枚举**生命表**里的全部实体
///   → LifeManager::get_alive      (0x454950)  逐个问存活
///     → TeamManager::get_team     (0x3c2120)  取队伍，置对应位
/// ```
///
/// 也就是说它数的是**生命表里的活实体**（士兵 **和** 靶子 —— 靶子有 `LifeInfo`，
/// 玩家实体没有），与 [`Match::team_has_survivor`] 同一条判据（`docs/150` §Q2）。
///
/// 队伍编号用 `graphwar_turn_manager::Team::id()`（`1`/`2`）——真值那两位也是
/// `Team1`/`Team2`，不是任意 u8。
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`get_alive_teams`（`0x473520`，640 字节）
// 我方：`Match::get_alive_teams`（逐位同构）/ `team_has_survivor`（判据本身）。
// 真值枚举**生命表**取活实体，再按队伍置两个位；行号锚 867:105 … 876:50。
// ─────────────────────────────────────────────────────────────────────
```

### `L1460` — fn team_has_survivor(&self, team: u8) -> bool
- Scope: `impl OfflineMatch`

```rust
/// 0x473520 从生命表查队伍。成员可以尚无坐标，离队后也可能保留生命记录。
```

### `L1467` — fn set_turn_limit(&mut self, limit: i64) -> Vec<String>
- Scope: `impl OfflineMatch`

```rust
/// 离线脚本只输入有上限的情形。实时入口及两字布局见 [`GraphwarGameStateManager::set_turn_limit`]。
```

### `L1473–L1486` — fn set_turn_count(&mut self, count: i64) -> Vec<String>
- Scope: `impl OfflineMatch`

```rust
/// 原版 `GraphwarGameStateManager::set_turn_count`（x86 **无独立体**，见下）。
///
/// 证据链（`docs/14` §11.6）：
///
/// * arm64 2.0.60 有**独立**符号 `GraphwarGameStateManager::set_turn_count`
///   （`0x4a8460`，`0x7c` 字节），紧邻 `set_turn_limit`（`0x4a84dc`，同样 `0x7c`），
///   两个函数体形状一致：写字段 + `GraphwarEventQueue::add_event` 一次；
/// * x86 上它**被内联掉了**：它的 panic 锚在 0x3e2830 / 0x46f690 / 0x4759f0 三处
///   （`fixtures/name_to_addr.tsv` 的"歧义"行给的候选正好是这三个），
///   没有剩下任何一处独立函数体 —— 所以表里它只能是"未知地址"。
///
/// 语义按 arm64 的体 + `queue_end_turn_trigger` 的报文（`docs/45`）落地：
/// 写 `turn_count`，再发一条 `TurnCountInfo`。上限/结束判定**不**在这里
/// （那在 [`Match::ending`] 与 [`Match::end_turn`]）。
```

### `L1495–L1517` — fn ending(&self) -> Option<Ending>
- Scope: `impl OfflineMatch`

```rust
/// 这一局结束了吗？`None` = 继续。
///
/// 对应真值 `0x4759f0`（回合末）里的**两个**结束入口，按它的顺序：
///
/// ```text
/// 0x475a64  cmp turn_count, turn_limit      ; ① 回合上限用尽（且上限被设过）
/// 0x475a6b  setae  /  0x475a77 test bpl,r15b
/// 0x475a80  test al,1  je END               ; ② Team1 没有活实体
/// 0x475a88  test dl,1  je END               ; ③ Team2 没有活实体
/// ```
///
/// 胜方（`[self+0x11f]` 那个字节的真实算法在 `set_state` `0x478133`–`0x478236`，
/// 逐行落成 [`crate::turnstate::winner_byte`]）：`0`=Team1、`1`=Team2、
/// `2`=没人（两边都没活实体）。
///
/// ⚠️ 本方法返回的 `winner` 是**实体队伍号**（`Some(team)`），不等于那个序号字节；
/// 换算与"可达输入上等价"的论证见 `docs/14` §11.4 与 [`Ending`] 的文档。
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`set_state`（`0x4780c0`）的结束分支 + `queue_end_turn_trigger`（`0x4759f0`）
// 我方：`Match::ending`。真值在 `set_state(EndingGame)` 里算胜方字节
// （`0x478133`–`0x478236`，见 `turnstate::winner_byte` 的表），
// 两个结束入口（回合上限 / 某队全灭）在 `queue_end_turn_trigger` 里。
// ─────────────────────────────────────────────────────────────────────
```

### `L1531` — `impl OfflineMatch > fn ending(&self) -> Option<Ending>`

```rust
// 原版结果字节 1 对应第二队。离线旧工具用 0/1，回放用 1/2。
```

### `L1543–L1552` — fn begin_turn(&mut self, player_id: i64, soldier_id: i64, now_ms: i64, time_mode: &str) ->...
- Scope: `impl OfflineMatch`

```rust
/// 开始一个回合：`TurnInfo` -> `EndOfTurnInfo` -> `GameStateInfo(WaitingForFunctions)`。
///
/// 顺序照真实抓包（`docs/43`）。
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`start_game`（`0x46f690`）与 `queue_end_turn_trigger` 共用的报文组
// 我方：`Match::begin_turn`（`TurnInfo` → `EndOfTurnInfo` → `GameStateInfo`）。
// 真值 `start_game` 的直接调用里有 `TurnManager::next_turn` 与
// `FunctionManager::set_function`，行号锚 191–255 与 572–625；
// 报文顺序本身来自抓包（`docs/43`），不是从反汇编读出来的。
// ─────────────────────────────────────────────────────────────────────
```

### `L1565–L1575` — fn end_turn(&mut self) -> Vec<String>
- Scope: `impl OfflineMatch`

```rust
/// 回合结束：推进 `turn_count`，结束条件见 [`Match::ending`]。
///
/// 依据真实抓包：`{"TurnCountInfo":{"turn_count":4}}` 之后紧跟
/// `{"GameStateInfo":{"game_state":"EndingGame"}}`（`docs/45`）；回合上限也走同一条出口
/// （`0x4759f0` 里 ①②③ 全都跳到 `0x475bac`）。
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`queue_end_turn_trigger`（`0x4759f0`，1376 字节）
// 我方：`Match::end_turn`。真值这个函数：
// `get_alive_teams` ×2 / `LifeManager::get_alive` / `set_alive` /
// `TurnManager::next_turn` / `set_state`（直接调用表），行号锚 839–906。
// ─────────────────────────────────────────────────────────────────────
```

### `L1589–L1594` — fn tick(&mut self, now_tick: i64) -> Vec<String>
- Scope: `impl OfflineMatch`

```rust
/// 推进到精确 `now_tick` 桶：先提交该 tick 的死亡队列，再提交该 tick 的障碍挖洞。
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`handle_tick`
// 我方：`Match::tick`（精确桶提交死亡与障碍销毁）+ `Match::handle_tick`（原版名）。
// 真值的三段职责见 `Match::handle_tick` 的文档与 `docs/14` §11.3。
// ─────────────────────────────────────────────────────────────────────
```

### `L1601` — fn drain_tick(&mut self, now_tick: i64) -> (Vec<String>, Vec<String>)
- Scope: `impl OfflineMatch`

```rust
/// 保留两个管理器的来源，供离线事件计数器分别记录 LifeInfo 与 DestroyObstacle。
```

### `L1614` — `impl OfflineMatch > fn drain_tick(&mut self, now_tick: i64) -> (Vec<String>, Vec<String>)`

```rust
// This aggregate already emitted the payload-bearing messages above.
```

### `L1619` — fn execution_deadline(&self) -> Option<u32>
- Scope: `impl OfflineMatch`

```rust
/// Scheduled end-turn tick `F` for the active execution batch.
```

### `L1624–L1631` — `impl OfflineMatch`

```rust
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`handle_tick`（`0x470840`，816 字节）。
// **已搬走**（任务 95）：`Match::handle_tick` 现在在
// [`crate::graphwar_game_state_manager`]（三段职责逐段标注、含体内那 1 处
// `add_event` = tag 30 `GameStateInfo{1}`，`0x470a49`）。
// 留在本文件的是它用到的机制 [`Match::tick`]（到期 `DestroyObstacle`），
// 因为那个队列（`pending_destroy`）是结算侧的字段。
// ─────────────────────────────────────────────────────────────────────
```

### `L1633–L1645` — fn fire(
- Scope: `impl OfflineMatch`

```rust
/// 处理一次开火，返回要广播的消息（顺序见模块注释）。
///
/// `owner_id` 是开火实体；`function_text` 是**未修正**的函数原文
/// （修正由 `resolve` 内部完成）。
///
/// 这是 [`Match::fire_batch`] 的 `N = 1` 特例：单发批的报文种类序列与
/// 逐发实现**逐字节相同**，所以 `SequentialTurns` 的行为没有被这次重构改动。
// ─────────────────────────────────────────────────────────────────────
// 原版边界：`fire_functions`（`0x470eb0`）+ `execute_results`（`0x472470`）
// 我方：`Match::fire` → `fire_batch` → {`fire_functions`, `execute_results`}。
// 边界就是这么切的：前一半算弹道（原版 5456 字节），后一半广播 + 落地
// （原版 4272 字节，四个调用点与我们的四类报文一一对应）。
// ─────────────────────────────────────────────────────────────────────
```

### `L1661–L1687` — fn fire_batch(&mut self, shots: &[Submission<'_>], now_ms: i64) -> Vec<String>
- Scope: `impl OfflineMatch`

```rust
/// **同时回合制的一批开火**：收集阶段拿到的全部提交，一次结算、一次广播。
///
/// 报文结构是 `docs/141` 从 130 个真回放的多发结算批里量出来的（`观测`）：
///
/// ```text
/// GameStateInfo(CalculatingResults)
/// FunctionInfo   × N            ① 先按类型分组（射击者顺序 = 提交顺序）
/// FunctionPoints × N            ①
/// GameStateInfo(SynchronizingResults)
/// [LifeQueuedDeath + EffectInfo(死亡)] × D   ② 按**弹丸飞行时间**排序
/// [QueueDestroyObstacle] × B                 ③ 回放不记录，位置无证据
/// (FunctionActive + EffectInfo(爆炸)) × N    ④ 与①同序
/// GameStateInfo(ExecutingResults)
/// ```
///
/// 三条要点，每条都有独立证据（`docs/141` §2–§4）：
///
/// 1. **几何并行**：所有弹道都对着**批开始那一刻**的士兵表与掩膜算，谁死不影响
///    别人的弹道（`docs/86` §5.1：152/152 死亡集合 = 逐发独立并集，多报 0）；
/// 2. **事件按飞行时间串行**：死者按"沿弹道到命中点的弧长"升序排列，
///    同一士兵只出现一次、归最早到达的那一发（`docs/86` §6：时刻判决 38:0）；
/// 3. **前缀按类型分组、后缀按发交替**：`FunctionInfo`/`FunctionPoints` 是
///    `N` 条同类连排，`FunctionActive+EffectInfo` 是每发一对（130/130 批实测）。
///
/// 队列里的顺序（①④里"谁排前面"）**不是** id 序、**不是**提交到达序，
/// 而是一个每局固定的全序（`docs/141` §4，判为 A 类）；本实现**照抄调用方给的
/// 顺序**，把那个不可复现的置换留在接线层。
```

### `L1690–L1691` — `impl OfflineMatch > fn fire_batch(&mut self, shots: &[Submission<'_>], now_ms: i64) -> Vec<String>`

```rust
// 原版这里也是两段：`fire_functions`（0x470eb0）算完每一发的弹道，
// 再调 `execute_results`（0x472470）广播。我们的切法与之对齐（docs/14 §11）。
```

### `L1696–L1715` — fn fire_functions(&self, shots: &[Submission<'_>]) -> Vec<ShotOutcome>
- Scope: `impl OfflineMatch`

```rust
/// 原版 `GraphwarGameStateManager::fire_functions`（**`0x470eb0`**，5456 字节）。
///
/// 真值在这一段里做的事（`analysis` 的直接调用表，`docs/14` §11）：
///
/// ```text
/// TurnManager::get_current_turn_soldiers   取这一回合该开火的人
/// PlanePosManager::get_position            取每人的起点
/// TeamManager::get_team                    取朝向（`Team::flip`）
/// FunctionManager::get_function_text       取提交的函数原文
/// （算弹道）
/// FunctionManager::set_function_points     写回终点
/// → GraphwarGameStateManager::execute_results
/// ```
///
/// 它的三个输入在真值里是从**函数表**现取的；我们的 `Submission` 由调用方给
/// （收集阶段的产物）。这条差别就是 `request_update_function` 尚未落地的部分
/// （`docs/14` §11 的"未实现"行）。
///
/// 本方法**只算几何、不改任何状态**：真值在这一段里写的是 `FunctionPoints`
/// （`set_function_points`），而我们的报文在 [`Match::execute_results`] 里统一发。
```

### `L1720–L1724` — fn fire_functions_with(
- Scope: `impl OfflineMatch`

```rust
/// [`Match::fire_functions`] 的**显式档位**版本。
///
/// 单独留一个入口的理由只有一条：`settle_order()` 读的是环境变量，而 `cargo test`
/// 是多线程的 —— 测试里改 `GW2_SETTLE_ORDER` 会与别的测试抢同一个进程。所以她
/// 走参数、产品路径走环境变量（默认档 [`DEFAULT_SETTLE_ORDER`]）。
```

### `L1730–L1741` — `impl OfflineMatch > fn fire_functions_with(`

```rust
// ① 几何并行：先把每一发的弹道都算完，用的是**批开始时**的士兵表与掩膜。
//    谁被打死**不影响**别人的弹道（士兵本就不挡弹道，`docs/30`）。
//
//    ⚠ 这只对**士兵表**成立，对**掩膜**不成立：同批更早爆炸的那几发会挖洞
//    （`docs/06-verification.md` (6-34.4)），所以"整批共用一张掩膜"是一个**假设**，不是事实。
//    它对应策略 [`SettleOrder::S1Message`]（旧行为）；其余档在 ③④ 段重算。
//
// **模式（`docs/06-verification.md` (6-33)）**：真值在**开火时**读"本局设置"那个字节
// （`0x4717b8` → config+0x39），结算函数把它原样转给采样器（`0x3c3091` → `%ecx`），
// 采样器 `test %r15b,%r15b` 分两支（`0x3c25f5` / `je 0x3c2923`）。
// 所以这里不是"新增一个入参"，而是**补上原来漏读的那个字节**：
// 缺了它，`DiffEqFunction` 局也在按 `y = f(x)` 采（515 批 / 550 发不可比）。
```

### `L1743–L1749` — `impl OfflineMatch > fn fire_functions_with(`

```rust
// ② 点列 + 第一遍解算。
//
//    点列**与掩膜无关**（`shot_points` 不吃掩膜：弹道只由函数与起点决定，
//    见 `docs/30` 的"士兵不挡弹道、障碍才挡"）⇒ 第二遍按别的顺序重解时
//    不必重采，只换"用哪张掩膜"。
//
//    第一遍的结果就是 S1 的答案，同时给出到达序的排序键（到停点的弧长）。
```

### `L1753–L1759` — `impl OfflineMatch > fn fire_functions_with(`

```rust
// 射手本人不参与致死判定 —— **这条规则现在在内核里**（`settle::resolve_owned`），
// 调用方不再预先剔除。理由（`docs/122` §4 / §6）：二进制在 `0x3c4452`
// （有弹道点）与 `0x3c3e81`（空弹道）内部就排除射手，而且**只比 id**。
//
// 2026-11-07 两处修正：
// ① 删掉调用方多余的 `1e-12` 位置排除（二进制没有这条）；
// ② 把"按 id 排除"下沉进内核，避免规则散落在调用方。
```

### `L1761–L1777` — `impl OfflineMatch > fn fire_functions_with(`

```rust
// 步长用**实况 SERVER_STEP（0.01）**，不是 0.5。
// `docs/136` 的几何探针给出：同一批回放，step=0.01 时 `end_x` 逐位相同 605/739；
// step=0.5 只有 27/739。
//
// **采样器吃的是「修正后函数文本」而不是「原文 + 全精度修正常数」**（2026-11 修，
// `docs/06-verification.md` (6-25)）。依据（arm64 2.0.60 逐指令）：
//   * `calculate_corrected_function`（`0x3b79a8`）= 原文 + 补齐 `)` + 偏移串；
//   * `calculate_function_offset_str`（`0x3b7c70`）= `c = y0 - f(∓x0)`，按 **`{:.3}`**
//     印成 `" - 6.861"`（`0x3b7d2c` 起：`fcmp`/`fabs` → `format` → 补 `" + "`/`" - "`）；
//   * 采样器 `calculate_function`（`0x3b5374`）拿到的树就是这串文本解析出来的，
//     所以轨迹里的常量是**印出来的三位小数**，不是全精度 `c`。
// 旧实现走 `resolve_owned(原文, …)`，内部按 `shifted_tokens`（全精度 `c`）平移，
// 与真值差 3 位小数的舍入量（1e-6~1e-3）—— 正是归因表 `Y2` 那一桶。
//
// **括号处理**（2026-11 第二次修，`docs/06-verification.md` (6-29)）：原文的括号既可能少
// （要补 `)`）也可能多（多出来的 `)` 会让我方 `parse` 截断、把追加的常数一起丢掉）。
// 采样串与报文串因此不是同一个串，见 [`balanced_texts`]。
```

### `L1797–L1803` — `impl OfflineMatch > fn fire_functions_with(`

```rust
// ③④ 到达序 + 逐发挖洞（S3 的第二遍）。
//
// 实现**只有一份** —— [`settle_in_order_with_holes`]，收敛层
// （`_scaffold::diffconv::ConvPredictor::fire_batch`）调的是同一个函数。
// 理由：65 号把这段写在内核里时收敛层没跟，两层口径分叉过一个版本
// （`docs/06-verification.md` (6-39.7) 第 4 条 → 6-42 修掉）；同构必须由**同一个函数**保证，
// 不能靠两份代码"看起来一样"。
```

### `L1817–L1836` — fn execute_results(
- Scope: `impl OfflineMatch`

```rust
/// 原版 `GraphwarGameStateManager::execute_results`（**`0x472470`**，4272 字节）。
///
/// 真值在这一段里直接调了四个东西（`analysis` 的直接调用表，`docs/14` §11）：
///
/// ```text
/// FunctionManager::set_function_active_tick     ← 我们发 FunctionActive
/// LifeManager::set_queued_death                 ← 我们发 LifeQueuedDeath
/// ObstacleManager::queue_destroy_obstacle       ← 我们发 QueueDestroyObstacle
/// PlanePosManager::get_position                 ← 我们发 EffectInfo 的坐标
/// EffectManager::add_effect  ×2                 ← 我们发两条 EffectInfo
/// ```
///
/// 两处 `add_effect`（arm64 `0x4a89ec` / `0x4a8cb0`，都**内联**）的实参不同：
/// 前者恒 `ExplosionEffect` + 自增 id（弹道停点），后者
/// **`effect_type = entity_effect_map[entity_id]`**，`effect_id` 仍来自同一个自增
/// 计数器，**查不到就一条都不发**（`0x4a8c38`）。见
/// `graphwar_entity_effect_manager` §5–§6。
///
/// 四个都对得上，所以 `0x472470` 的行为边界就是本方法：**一次齐射的广播 + 落地**。
/// 报文顺序与分组见 [`Match::fire_batch`] 的文档（`docs/141` §2–§4）。
```

### `L1845–L1846` — `impl OfflineMatch > fn execute_results(`

```rust
// Original stable sort compares the full unsigned u32 sample index only,
// preserving input order on ties, then deduplicates first occurrence per entity ID.
```

### `L1861–L1864` — `impl OfflineMatch > fn execute_results(`

```rust
// ---- 广播阶段 ----
// 模式在**本方法里也要读一次**：修正常数只在 `NormalFunction` 局加
// （`DiffEq` 局 `corrected_function == function`，550/550，`docs/142` §3）；
// Hole 与 Explosion 坐标直接来自原采样末点 `out.stop`，不在广播阶段重算函数。
```

### `L1866` — `impl OfflineMatch > fn execute_results(`

```rust
// ① 按类型分组的前缀
```

### `L1869–L1870` — `impl OfflineMatch > fn execute_results(`

```rust
// 发出去的是**只补括号、不删**的那一串（回放 `corrected_function` 逐字节同形）；
// 采样用的另一串见 [`balanced_texts`]。`DiffEq` 局两个串都不带修正常数。
```

### `L1888–L1891` — `impl OfflineMatch > fn execute_results(`

```rust
// ② 死亡块：顺序 = 完整无符号采样下标稳定排序（去重保留首次）
//
// 特效类型照抄登记表，查不到则不发 EffectInfo；
// 仅向 LifeState 入队精确死亡桶 D = T + 60 + floor(I / 30)，不提前标死或移除士兵。
```

### `L1913–L1914` — `impl OfflineMatch > fn execute_results(`

```rust
// ③ 挖洞块：直接使用原始采样停点 `out.stop`，入队精确桶 H = T + 60 + floor(Istop / 30)。
// 排队阶段不修改实际掩膜 `self.mask`，仅在 `Match::tick(H)` 消费该桶时真正挖洞。
```

### `L1929` — `impl OfflineMatch > fn execute_results(`

```rust
// ④ 每发一对 `FunctionActive(A = T + 60)` + `ExplosionEffect(E = T + 60 + floor(L / 30))`
```

### `L1949–L1950` — `impl OfflineMatch > fn execute_results(`

```rust
// LifeQueuedDeath and future EffectInfo announce the schedule; live life
// tables, soldier geometry, and terrain commit only at exact TickEvent buckets.
```

### `L1961` — fn finish_execution(game: &mut Match, execution_tick: u32) -> u32
- Scope: `mod tests`

```rust
// Deliver every real integer tick through the scheduled deadline.
```

### `L1972–L1975` — fn bracket_balancing_splits_emitted_and_sampled_text()
- Scope: `mod tests`

```rust
/// 真值的括号规则（回放 1291 发里的 8 多 / 11 缺，`docs/06-verification.md` (6-29.4)）：
/// * **发出去**的串只补括号、从不删（多出来的 `)` 原样保留）；
/// * **采样**用的串把没有配对的 `)` 去掉 —— 否则我方 `parse` 在那里截断，
///   追加的修正常数被整段丢掉，弹道退化成 1 个点。
```

### `L1978` — `mod tests > fn bracket_balancing_splits_emitted_and_sampled_text()`

```rust
// 缺 `)`：两个串都是"补到平衡"（真值 11/11 这么做）
```

### `L1983–L1984` — `mod tests > fn bracket_balancing_splits_emitted_and_sampled_text()`

```rust
// 多 `)`：发出去的串**逐字符不变**（回放 `corrected_function` 就是这样），
// 采样串去掉那一个多余的 `)`。样本原文来自 `1782675382#0`。
```

### `L1990` — `mod tests > fn bracket_balancing_splits_emitted_and_sampled_text()`

```rust
// 采样串真的能走过第一步：`(x0, y0)` 被修正常数接上了。
```

### `L2004` — `mod tests > fn bracket_balancing_splits_emitted_and_sampled_text()`

```rust
// 端点与回放 `EffectInfo(ExplosionEffect)` 逐位相同（`docs/06-verification.md` (6-29.4)）
```

### `L2010–L2012` — `mod tests`

```rust
// ─────────────────────────────────────────────────────────────────────
// 函数模式（`docs/06-verification.md` (6-33)）：模式来自 `FunctionModeInfo`(46)，开火路径现读
// ─────────────────────────────────────────────────────────────────────
```

### `L2014–L2021` — `mod tests`

```rust
// ===================================================================
// T59 真值（**冻结语料 403 份快照**的实测值）—— 观测档
// ===================================================================
// 复算：`.reference/venv/bin/python tools/gen_test_expectations2.py`
//        → `fixtures/test_expectation_truth2.tsv` 的 `G/*`、`D06`、`D07` 段（`--check` 只比对）。
// 语料指纹：`fixtures/guardrails.json` 的 `corpus`（403 份逐份 sha256）。
//
// 这些常量把原本"我方实现自洽"的期望值换成真机报文长什么样。
```

### `L2023` — const REAL_MODE_DOMAIN: [(&str, usize); 2] = [("NormalFunction", 550), ("DiffEqFunction", ...
- Scope: `mod tests`

```rust
/// 真语料 `FunctionModeInfo` 的取值域**只有**两个：`NormalFunction` 550 / `DiffEqFunction` 320。
```

### `L2025` — const REAL_DIFFEQ_VERBATIM: (usize, usize) = (550, 550)
- Scope: `mod tests`

```rust
/// DiffEq 局定稿报文：**550/550** 条 `corrected_function == function`（原文照发，0 例外）。
```

### `L2027–L2028` — const REAL_DESTROY_DELAY: (usize, i64, i64, usize) = (503, 69, 205, 294)
- Scope: `mod tests`

```rust
/// 真语料 `DestroyObstacle` 相对**批开始 tick** 的延迟：n=503、min=69、median=205 tick；
/// 294 个批里有 `DestroyObstacle`（回放不记 `QueueDestroyObstacle`）。
```

### `L2030–L2031` — const REAL_EXPLOSION_AT_END: (usize, usize, usize) = (1050, 1179, 1291)
- Scope: `mod tests`

```rust
/// 真语料 1291 条 `FunctionPoints` 里，`ExplosionEffect.pos_x == end_x`：**1050 逐位**、
/// **1179 在 1e-4 内** ⇒ 爆炸点是由停点算出来的（不是我方挑的口径）。
```

### `L2033` — const REAL_SINGLE_SHOOTER_SELF_KILL: (usize, usize) = (950, 0)
- Scope: `mod tests`

```rust
/// 真语料 950 个**单射手批**里，射手自己的 id 出现在死亡集合的次数 = **0**。
```

### `L2035–L2036` — const REAL_BATCH_KIND_SEQS: [(&str, usize); 4] = [
- Scope: `mod tests`

```rust
/// 真语料 1089 个结算批的**事件种类序列** top-4（去掉连续重复后）：
/// FInfo+Points+Active+Explosion 564 / +Death 222 / +Death+Destroy 158 / +Destroy 136。
```

### `L2048–L2049` — fn function_mode_comes_from_the_room_and_from_the_info_event()
- Scope: `mod tests`

```rust
/// 模式的两个来源必须同义：`Match::new` 读房间字符串；`FunctionModeInfo` 事件走 setter。
/// 极性 `0 = NormalFunction / 1 = DiffEqFunction`（`docs/07` §5.2 的枚举判别值）。
```

### `L2061–L2062` — `mod tests > fn function_mode_comes_from_the_room_and_from_the_info_event()`

```rust
// `FunctionModeInfo` 的落地：46 号事件写的是设置里的那个字节，
// 开着局也能改（二进制写手 `0x3e2b1b`，读者是**每次开火** `0x4717b8`）。
```

### `L2070` — `mod tests > fn function_mode_comes_from_the_room_and_from_the_info_event()`

```rust
// 线上字符串 ↔ 枚举：判别值就是 `MODE_NAME_TABLE` 的下标（逐位）
```

### `L2076` — `mod tests > fn function_mode_comes_from_the_room_and_from_the_info_event()`

```rust
// T59 真值：真语料 `FunctionModeInfo` 只出现这两个字符串（550 / 320 次）
```

### `L2087–L2094` — fn diffeq_room_samples_the_same_function_with_rk4()
- Scope: `mod tests`

```rust
/// 同一发函数在两种模式下的**点序列不同**，且微分方程局与采样器直调逐位相同。
///
/// 这一条是"内核真的换了采样器"的证据：改之前 `fire_functions` 写死 `Mode::Normal`，
/// 两种局算出来的 `end_x` 一定一样（那是 515 批不可比的成因）。
/// T59：**部分换真值**。真语料有 550 个 DiffEq 发次（`REAL_MODE_DOMAIN[1].1`），且
/// `batch_conv --policy strict` 在 637/1080 批上逐字节命中真实报文 ⇒ Ode 轴整体被真报文压着；
/// 但"同一条函数在 Normal/Ode 下点数不同"这条**对比**本身在真语料里没有对应物
/// （每一发只跑一种模式）⇒ 这一条保留为契约断言。
```

### `L2097–L2098` — `mod tests > fn diffeq_room_samples_the_same_function_with_rk4()`

```rust
// `y` 作被积函数：Normal 下 `y = f(x)` 是一条水平线（`y` 是变量 = 0? 不，解析器把
// 未知变量当 0），Ode 下 `dy/dx = y` 从 y0 起指数增长 —— 两者几何完全不同。
```

### `L2116` — `mod tests > fn diffeq_room_samples_the_same_function_with_rk4()`

```rust
// 内核路径必须与"直接拿 Mode::Ode 调采样器"逐位相同（不许再写死 Normal）
```

### `L2126–L2130` — fn diffeq_room_emits_the_function_text_verbatim()
- Scope: `mod tests`

```rust
/// 微分方程局：`corrected_function` **原文照发**（不加 `± c.ddd`，也不补括号）。
///
/// 证据（观测）：全语料 550 发 DiffEq 的 `corrected_function == function` 零例外；
/// 其中 2 发括号不平衡（`1782760485` / `1783013297`），回放**没有**补 `)` ⇒
/// 修正文本那一步整个被跳过（连补括号这个副产物也不出现）。
```

### `L2134` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim()`

```rust
// 括号不平衡：15 个 `(`、0 个 `)`（回放 `1782760485` 那条的形状）
```

### `L2141` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim()`

```rust
// T59 真值：真语料 550/550 条 DiffEq 定稿报文都是 corrected == function（0 例外）
```

### `L2144` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim()`

```rust
// Normal 局同一发会带修正常数（对照，证明这条测试不是空转）
```

### `L2153–L2155` — fn diffeq_room_hole_point_is_the_stop()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim()`

```rust
/// 微分方程局挖洞点 = 停点（不重算）。Normal 局才会用印刷版修正文本回代。
/// T59：**换不了**（如实登记）—— 真语料里 DiffEq 发的 `ExplosionEffect.pos` 与 `end` 的关系
/// 只在 `G09` 的统计里出现（无法把某一发的两个数拆开验"不重算"）⇒ 契约断言。
```

### `L2161` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn diffeq_room_hole_point_is_the_stop()`

```rust
// Normal：`end_x` 相同、`y` 用修正文本重算（与 `diffconv::explosion_point` 同源）
```

### `L2190` — fn fire_emits_captured_turn_sequence()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim()`

```rust
/// 报文顺序必须与真实抓包一致（docs/43）。
```

### `L2193` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn fire_emits_captured_turn_sequence()`

```rust
// 一个"被障碍挡住、没打死人"的回合（与抓包里那一回合同形）
```

### `L2210` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn fire_emits_captured_turn_sequence()`

```rust
// 状态名也要对
```

### `L2231–L2232` — fn tick_comes_from_the_clock()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim()`

```rust
/// T59 真值（派生）：真语料 60 s 档 = 3600 tick ⇒ **1 s = 60 tick**（与 `docs/06-verification.md` (6-44) 实测一致）。
/// 但"`5 + 1000 ms → 65`"这个具体算式仍是我方接口的约定（毫秒→tick 的取整位置没有真报文可观测）。
```

### `L2237` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn tick_comes_from_the_clock()`

```rust
// Execution tick is 5 + 60 = 65; launch announcement is scheduled at A = T + 60 = 125.
```

### `L2245–L2247` — fn blocked_shot_also_queues_obstacle_destruction()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim()`

```rust
/// T59 真值（观测）：真语料 294 个批里有 `DestroyObstacle`（503 条），而 `QueueDestroyObstacle`
/// **回放从不记录**（`Policy::unobserved_kinds`）⇒ "被挡住要排队销毁"里的**排队**这一步没有真报文
/// 对应物，只有"销毁真的发生了"有。这一条保留为契约断言（排队 → 到期的链路由图内断言覆盖）。
```

### `L2255` — fn full_turn_sequence_matches_capture()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction()`

```rust
/// 一整回合的报文种类序列，必须与抓包一致（docs/43）。
```

### `L2271` — inline: `"TurnInfo", "EndOfTurnInfo", "GameStateInfo",`

```rust
// 回合开始
```

### `L2273` — inline: `"QueueDestroyObstacle", "FunctionActive", "EffectInfo", "GameStateInfo",`

```rust
// 开火
```

### `L2274` — inline: `"TurnCountInfo",`

```rust
// 回合结束
```

### `L2288` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn end_turn_counts_and_detects_annihilation()`

```rust
// 第一回合：没人死，只推进计数
```

### `L2292` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn end_turn_counts_and_detects_annihilation()`

```rust
// 打死 2 号（Team2 全灭）
```

### `L2305` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks()`

```rust
// 基准 (tick=0, ms=0)，fire 在 1000ms 处 -> 当时 tick = 60
```

### `L2308` — inline: `let queued_at = 60;`

```rust
// tick_at(0, 0, 1000)
```

### `L2323` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks()`

```rust
// Keep the frozen corpus aggregate, comparing the dynamic index-derived delay.
```

### `L2335–L2339` — fn end_x_of(msg: &str) -> Option<f64>
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks()`

```rust
/// 从一条 `FunctionPoints` 报文里取 `end_x`。
///
/// ⚠️ 不要用 `strip_prefix` 卡死浮点写法：线上格式是 serde_json/ryu
/// （`"start_x":10.0`），而本仓库曾经用 `format!("{}")` 打成 `10`。
/// 这里按**字段名**取，两种写法都吃得下（`docs/06-verification.md` (6-30)）。
```

### `L2351–L2352` — fn blocked_shot_punches_a_hole_in_the_mask()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks()`

```rust
/// T59：**部分换真值** —— 真语料里"撞障碍后弹道继续"体现为同一批的 `DestroyObstacle` +
/// `ExplosionEffect`（294 批）；具体停点 x 的我方数值没有逐发真值 ⇒ 保留为契约断言。
```

### `L2362` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask()`

```rust
// Only real due ticks carve the first hole.
```

### `L2373–L2377` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask()`

```rust
/// **挖洞点 = 爆炸点**，不是采样停点（`docs/14-turn.md` §12）。
///
/// 真值来自回放 1782640836 批#1：`FunctionPoints.end_x = 21.50120415902081`，
/// 该批的 `DestroyObstacle` / `ExplosionEffect` 都是 `(21.50120415902081, 0.0)`；
/// 我方采样停点是 `(21.50120415902081, -7.964500098012195e-05)`（差在 y）。
```

### `L2379–L2381` — fn hole_point_is_the_explosion_point_not_the_sampled_stop()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask()`

```rust
/// T59 真值（观测）：真语料 1291 条 `FunctionPoints` 里 **1050** 条 `ExplosionEffect.pos_x`
/// 与 `end_x` **逐位相同**、**1179** 条在 1e-4 内 ⇒ "爆炸点 = 停点 x + 修正文本重算 y"
/// 是真报文的行为，不是我方口径选择。
```

### `L2389` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn hole_point_is_the_explosion_point_not_the_sampled_stop()`

```rust
// DiffEq 局不重算：`corrected_function == function`，爆炸点就是停点
```

### `L2391` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn hole_point_is_the_explosion_point_not_the_sampled_stop()`

```rust
// T59 真值：真报文里爆炸点 x 与 end_x 的关系（1050 逐位 / 1179 在 1e-4 内 / 1291 总数）
```

### `L2397–L2399` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask()`

```rust
// -----------------------------------------------------------------------
// 批内结算顺序（`dispatch/65`，`docs/06-verification.md` (6-39)；收敛层跟进见 6-42）
// -----------------------------------------------------------------------
```

### `L2401–L2407` — fn settle_order_switch_preserves_historical_matrix_and_defaults_to_original_sample_order()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask()`

```rust
/// 六档的短名/解析必须闭合，默认档必须是**扫出来的那一档**。
///
/// 这条不是形式主义：`GW2_SETTLE_ORDER` 拼错会**静默退回默认档**，而"改了但没生效"
/// 是本项目反复踩的坑。名字与解析不闭合，扫描器就会把 6 格扫成 1 格。
/// T59 真值（观测）：真语料 1089 批的事件种类序列 top-4 见 `REAL_BATCH_KIND_SEQS`
/// （爆炸特效永远在 `FunctionActive` 之后、死亡在爆炸之前、`DestroyObstacle` 最后）⇒
/// "先落命中/挖洞、再落到达"这条顺序在真报文里成立。
```

### `L2410` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn settle_order_switch_preserves_historical_matrix_and_defaults_to_original_sample_order()`

```rust
// T59 真值：真语料的批内种类序列（前四名，逐条计数）
```

### `L2417` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn settle_order_switch_preserves_historical_matrix_and_defaults_to_original_sample_order()`

```rust
// 挖洞档：S3/S4/S5/S6；S1/S2 不挖（洞由 `execute_results` ③ 事后落地）
```

### `L2430–L2442` — fn arrival_order_makes_earlier_holes_visible()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask()`

```rust
/// **同批更早爆炸那一发挖的洞，对后解算的那一发可见**（`docs/06-verification.md` (6-39.4) 的机制）。
///
/// 几何是手搭的，不用回放：一堵竖墙在 `x = 0`（半径 1 的圆盘沿 y 排开），
/// 两发都从右边水平向左打（常数函数，`y` 由起点决定）：
///
/// * `owner=1` 从 `(10, 0.0)` 出发 —— 先到（弧长更短）
/// * `owner=2` 从 `(12, -0.1)` 出发 —— 后到，且它的路径从 1 号挖的洞里穿过
///
/// 报文顺序故意给成 `[2, 1]`（后到的排在前面），于是三种读法分得开：
///
/// * **S1**（报文序 + 共用掩膜）：2 号对着完好的墙停住；
/// * **S2**（到达序 + **不**挖洞）：与 S1 **逐位相同** —— 只换序对几何没有任何影响；
/// * **S3**（到达序 + 逐发挖洞）：1 号先解、在墙上挖洞，2 号从洞里穿过去 ⇒ 停得更靠左。
```

### `L2445` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn arrival_order_makes_earlier_holes_visible()`

```rust
// 墙：x = 0 上从 y=-3 到 3 排一串半径 1 的圆盘（`rasterize` 的单位是棋盘单位）
```

### `L2463` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn arrival_order_makes_earlier_holes_visible()`

```rust
// ① 两发都必须真的撞在墙上（否则这个几何什么都没量到）
```

### `L2465` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn arrival_order_makes_earlier_holes_visible()`

```rust
// ② 顺序对几何没有任何影响（S2 == S1，逐位）
```

### `L2468` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn arrival_order_makes_earlier_holes_visible()`

```rust
// ③ 1 号是**先到**的那一发：它在 S1 里就停在同一处（洞对挖洞者自己不可见）
```

### `L2470` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn arrival_order_makes_earlier_holes_visible()`

```rust
// ④ 2 号解得更晚 ⇒ 它看得见 1 号的洞 ⇒ 停点必须变，而且停得更靠左（洞挖穿了墙）
```

### `L2478` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn arrival_order_makes_earlier_holes_visible()`

```rust
// ⑤ 报文序给洞（S6 = 55 号的 `prefix`）：2 号排在前面 ⇒ 它**看不到** 1 号的洞
```

### `L2480` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn arrival_order_makes_earlier_holes_visible()`

```rust
// ⑥ S4（整数 tick 序）与 S3 同一序（两发的飞行 tick 不同）⇒ 停点相同
```

### `L2482` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn arrival_order_makes_earlier_holes_visible()`

```rust
// ⑦ 两发的点列**一字节都没变**（洞只改停点，不改弹道采样）
```

### `L2486–L2490` — fn queued_and_expired_destroy_points_are_identical()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask()`

```rust
/// 排队点与到期点必须是**同一个点**（原版 503/503 逐位相同），
/// 且该点与采样停点的 y 不同 —— 后者正是"我方挖洞点在回放里不存在"的原因。
/// T59：**换不了做全**（如实登记）—— 回放只记 `DestroyObstacle`、不记 `QueueDestroyObstacle`，
/// 所以"两条路径的点相同"没有办法用真报文验证；真报文能验的是 `DestroyObstacle` 的延迟量级
/// （`REAL_DESTROY_DELAY`）。
```

### `L2494–L2495` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical()`

```rust
// 起点 y 取一个"印出来会被截断"的值：0.123456 ⇒ 修正文本 `" + 0.123"`。
// 弹道是常数 `0.00 + c`，所以整条线都在 y=0.123456，必然撞上 (-5,0) 半径 1 的障碍。
```

### `L2512–L2513` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical()`

```rust
// 挖洞点 y = 印出来的修正文本（`" + 0.123"`）算出来的 0.123；
// 采样停点 y = 0.123456。两者差 4.56e-4 —— 正是那 200 例的成因。
```

### `L2518–L2521` — fn friendly_fire_kills_teammates_in_path_order()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical()`

```rust
/// 友军误伤（用户游戏内实测：会致死），且按弹道**先后顺序**结算。
/// T59 真值（观测）：真语料 198 个含 ≥2 条死亡的批里 196 个死亡 `start_tick` 单调不减 ⇒
/// "按弹道先后结算"有真报文背书；但"友军也会被打死"这一条的真值只有用户游戏内实测
/// （`docs/` 里登记的 observations），语料里没有标注队伍归属的死亡事件 ⇒ 部分。
```

### `L2525` — inline: `Target { id: 1, x: -10.0, y: 0.0, radius: 0.5 },`

```rust
// 射手（Team1）
```

### `L2526` — inline: `Target { id: 2, x: -2.0, y: 0.0, radius: 0.5 },`

```rust
// 队友（Team1）
```

### `L2527` — inline: `Target { id: 3, x: 5.0, y: 0.0, radius: 0.5 },`

```rust
// 敌人（Team2）
```

### `L2533` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn friendly_fire_kills_teammates_in_path_order()`

```rust
// 水平直线向右：先穿过队友 2，再穿过敌人 3
```

### `L2550` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn killed_soldiers_leave_the_field()`

```rust
// 第二个射手再打同一位置，不应重复记录同一个人
```

### `L2569` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself()`

```rust
// T59 真值：真语料 950 个单射手批里，射手 id 出现在死亡集合的次数 = 0
```

### `L2573–L2575` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself()`

```rust
// -----------------------------------------------------------------
// 接线：射手轮转 + 按士兵的 AI 进化（`docs/117-server-wiring.md`）
// -----------------------------------------------------------------
```

### `L2577–L2578` — fn wired(ai: AiConfig, bots: &[i64]) -> Match
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself()`

```rust
/// 无遮挡的四人局面。坐标与 `graphwar_game_server` 的固定布局一致，但**没有障碍**，
/// 所以"哪一发打死谁"是确定的，可以写死在断言里。
```

### `L2589` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn wired(ai: AiConfig, bots: &[i64]) -> Match`

```rust
// 士兵顺序原样给（`docs/98` §6-C：顺序不是我推的，是调用方给的）。
```

### `L2598` — fn replay_ai() -> AiConfig
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself()`

```rust
/// 不限时的 AI 配置（可复现；墙钟截断属 `docs/06-verification.md` (6-17.2) 的 B 类）。
```

### `L2610` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn turn_rotation_decides_the_shooter()`

```rust
// 游标初值 0 + "先自增再取"（`docs/109` §2.2）⇒ 先手是 `soldiers[1]`，不是 `[0]`。
```

### `L2615` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn turn_rotation_decides_the_shooter()`

```rust
// `flip` 由**队伍**决定（`docs/105`），接口里没有坐标。
```

### `L2620` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn turn_rotation_decides_the_shooter()`

```rust
// 回绕到各自的下一位（游标是**每玩家**一份）。
```

### `L2629` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn dead_soldier_is_skipped_by_the_rotation()`

```rust
// 231 在 (-10,0) 朝 +x 打水平线，穿过 (10,0) 的 233。
```

### `L2633` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn dead_soldier_is_skipped_by_the_rotation()`

```rust
// 玩家 230 的游标仍是 0 ⇒ 先自增到 1 = 233（死）⇒ 再自增回绕到 0 = 232。
```

### `L2636` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn dead_soldier_is_skipped_by_the_rotation()`

```rust
// 232 活着 ⇒ 下一次还是它（跳过只对死者发生）。
```

### `L2655` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn all_dead_roster_still_announces_zero()`

```rust
// `Some(0)`：**仍然**广播 `TurnInfo{p,0}`（`0x463fd0`，`docs/109` §2.4）。
```

### `L2664–L2666` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn timeout_skips_the_player_without_moving_the_cursor()`

```rust
// ⚠️ "回合超时 = 跳过该玩家"是**用户口述、未独立验证**的规则
// （`docs/HANDOVER` §7.10 第 2 条）。本测试只钉住"这个分支做了什么"，
// 不是"真游戏就是这么做的"。
```

### `L2677` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn timeout_skips_the_player_without_moving_the_cursor()`

```rust
// 游标**不推进**（本实现的取法；真行为未定，见 `docs/109` §2.7 第 1 条）。
```

### `L2692` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_evolves_only_for_computer_players_and_only_its_own_soldier()`

```rust
// 没有电脑玩家 ⇒ 一次都不跑（`computer_player_manager` 只服务电脑玩家）。
```

### `L2697` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_evolves_only_for_computer_players_and_only_its_own_soldier()`

```rust
// 标成电脑玩家 ⇒ 只为**轮转判出来的那个**士兵进化一次。
```

### `L2704` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_evolves_only_for_computer_players_and_only_its_own_soldier()`

```rust
// 同一玩家的另一个士兵、另一个玩家的士兵都不该被动过（`docs/98` §3.3）。
```

### `L2732–L2733` — fn wiring_is_deterministic_for_the_same_seed()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself()`

```rust
/// 同一 seed + 同一串回合 + 不限时 ⇒ 函数槽**逐位相同**
/// （`docs/06-verification.md` (6-17.1) 的"给定同一串消息，状态转移函数逐位"）。
```

### `L2760–L2761` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_budget_defaults_to_the_game_value()`

```rust
// 真游戏 25 s（`0x51b7cf cmp $0x19`，`docs/93`）。此前 `evolve()` 传的是 `None`，
// 上限**实际没生效**；接线后默认必须接上。
```

### `L2769–L2771` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself()`

```rust
// -----------------------------------------------------------------
// AI 说话：token → 文本 → `FunctionInfo`（`docs/127-ai-speaks.md`）
// -----------------------------------------------------------------
```

### `L2773` — fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage>
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself()`

```rust
/// 本回合 AI 报的那条 `FunctionInfo`（键盘名 + 字段都过一遍协议解析器）。
```

### `L2782–L2783` — fn ai_turn_broadcasts_its_function_as_text()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage>`

```rust
/// **接线验收（内核层）**：电脑玩家的回合里必须有一条 `FunctionInfo`，
/// `owner_id` 是 **soldier_id**、文本是槽里 token 的 `to_text`、修正字段是 `null`。
```

### `L2789` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage> > fn ai_turn_broadcasts_its_function_as_text()`

```rust
// 回合头三条 + AI 的一条，顺序照真实抓包（`FunctionInfo` 在 `WaitingForFunctions` 之后）。
```

### `L2800` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage> > fn ai_turn_broadcasts_its_function_as_text()`

```rust
// 文本**只**来自槽里的 token（不是常量、不是客户端给的那条 "0.00"）。
```

### `L2804` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage> > fn ai_turn_broadcasts_its_function_as_text()`

```rust
// 提交时没有修正文本（抓包帧 135/158/200）。
```

### `L2807` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage> > fn ai_turn_broadcasts_its_function_as_text()`

```rust
// 与 `TurnStart.evolution`（同一份 token）同源。
```

### `L2812` — fn human_turns_do_not_speak()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage>`

```rust
/// 人类玩家的回合**一条都不多**（不替人类编函数）。
```

### `L2821` — fn each_ai_speaks_for_its_own_soldier()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage>`

```rust
/// 多个 AI：各说各的，`owner_id` 各自是自己的 `soldier_id`，文本各自对应自己的槽。
```

### `L2835` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage> > fn each_ai_speaks_for_its_own_soldier()`

```rust
// 互换就说明写串了：各自的文本必须等于各自槽里的 token 转出来那份。
```

### `L2841` — fn ai_function_info_owner_is_the_soldier_not_the_player()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage>`

```rust
/// `owner_id` 不是 `player_id`：玩家 229 的射手是 231，报文里必须是 231。
```

### `L2849` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage> > fn ai_function_info_owner_is_the_soldier_not_the_player()`

```rust
// `Match::fire` 那条（修正版）也是同一个 owner_id。
```

### `L2859–L2860` — fn empty_slot_speaks_the_captured_empty_form()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage>`

```rust
/// 空槽（还没进化过）也得能发：与抓包里那条空 `FunctionInfo` 同形；
/// 修正版就是抓样的 `" + 10.990"`（`docs/24` §6.2）。
```

### `L2875–L2876` — fn ai_text_round_trips_through_the_parser()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage>`

```rust
/// AI 的文本**能被 `parse` 吃回去**（`docs/119` §5：`to_text` 不是单射，
/// 但"文本 → token → 文本"对本局这批 token 是恒等 —— 不动点）。
```

### `L2902` — fn population_scope_is_explicit()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage>`

```rust
/// 独立对局工具的显式缓存选项。原版按玩家下的士兵区分。
```

### `L2918–L2921` — fn player_info_message_matches_the_captured_bytes()
- Scope: `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage>`

```rust
/// `PlayerInfo` 的报文文本必须与抓包**逐字节**相同（`docs/139` §4）。
///
/// 夹具里那两行是原版客户端的入向报文（`fixtures/protocol_match.jsonl:36–37`），
/// 所以这条测试同时钉住"字段名 / 顺序 / 没有空白"三件事。
```

### `L2929` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage> > fn player_info_message_matches_the_captured_bytes()`

```rust
// 第二个样本（同一个 connection_id 上的第二名玩家）也走同一个函数。
```

### `L2934` — `mod tests > fn diffeq_room_emits_the_function_text_verbatim() > fn blocked_shot_also_queues_obstacle_destruction() > fn destroy_is_delayed_by_measured_ticks() > fn blocked_shot_punches_a_hole_in_the_mask() > fn queued_and_expired_destroy_points_are_identical() > fn shooter_never_kills_itself() > fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage> > fn player_info_message_matches_the_captured_bytes()`

```rust
// 解析回来仍然是一条单键消息，键名 = `PlayerInfo`（客户端按它分派）。
```
