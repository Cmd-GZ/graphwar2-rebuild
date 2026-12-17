# Reverse-Engineering Annotations: `src/graphwar_level_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_level_manager.rs`)
- **Current location**: `src/graphwar_level_manager.rs`
- **Migrated comment lines**: 726 full-line comments (421 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L50`

```rust
//! `graphwar_level_manager` —— 原版同名模块的还原（原版 40 个可归属函数）。
//!
//! ## 这个模块在原版里是什么（观测）
//!
//! `fixtures/module_funcs.tsv` 给出 **40 个**带 `core::panic::Location` 锚的函数、
//! 590 个引用点（`docs/coverage-matrix.tsv`），地址全部落在 `0x499740`…`0x4ad3ff`
//! 这一段连续区间里。按调用形态可以把它们分成**四类**，40 个一个不多一个不少：
//!
//! | 类 | 个数 | 地址 | 判据 |
//! |---|---|---|---|
//! | 关卡命令分派 | 1 | `0x499740` | 体内 21 条 `level_<n>` 键比较 + 8 关分支体内联（`docs/10` §6） |
//! | 关卡开场臂 | 13 | 见 [`FUNCTIONS`] | 每个都调 `0x466d20`（关卡开场驱动）+ 一串 `graphwar_mode_manager` 设置器 |
//! | 障碍生成预设闭包（A） | 6 | `0x49e570` `0x49eab0` `0x49f1c0` `0x49f370` `0x4a5e80` `0x4a93e0` | 作为 `.data.rel.ro` 闭包记录挂在 `0x466d20` 的第 3 个实参（`rdx`）上，`+0x20` 槽是生成本体 |
//! | 布局验收闭包（B） | 20 | 见 [`FUNCTIONS`] | 同一次调用的第 5 个实参（`r8`），在 `0x46716a` 检查当前布局 |
//!
//! 另外 4 个"预设"本体（`0x49fe80` `0x4a12f0` `0x4a2410` `0x4a2da0`）与 1 个第二闭包
//! （`0x49f360`）**没有** Location 锚，因此不在这 40 个里，但它们同样是本模块的代码
//! （四个散布闭包各有 24 B FDE，占用 32 B 对齐区间，见 `fixtures/campaign_callbacks.tsv`）。
//!
//! ## 已还原的部分（以及每一格证据在哪）
//!
//! 1. **21 关的 UI 记录**（[`LEVELS`]）—— 来自 [`GraphwarLevelManager::new`] 的 21 次插入（`0x4ad380`）：
//!    `level_<n>` 键、`Level <n>` 标题、`.rodata` 里的描述、以及每关 4 字节模式四元组。
//!    **逐位**：描述串在 `.rodata` 里按固定长度读取，每条记录各有一条
//!    `mov qword ptr [rsp + 0x38], <len>`，`<len>` 与串长 21/21 相等；
//!    模式四元组是 21 条 `mov dword ptr [rsp + 0x58], <imm32>`（`0x4ad4dd`…`0x4aefdf`）。
//! 2. **21 关的开局参数**（[`SETUPS`]）—— 障碍预设 / `min_count` / 士兵数 / 目标数 /
//!    Bot 难度 / 回合上限。数据源与复算方式：`tools/campaign_params.py`（字节图案扫描，
//!    每个候选都要对上一个已知操作数），交叉验证是 385 份回放的运行时事件
//!    （`docs/10` §4 的 `R` 列，21/21 一致）。
//! 3. **`campaign.save` 的读写语义**（[`parse_level_key`] / [`decode_save`] /
//!    [`encode_save`] / [`save_action`]）—— 读 `0x418170` → 解析 `0x417ef0`，
//!    写 `0x4183b0`（单调）。**逐位**。
//! 4. **障碍生成的分派**（[`generate_obstacles`]）—— 把"预设"落到
//!    `graphwar_level_generator` 里已逐位复现的两个生产者上。
//!
//! 5. **战役运行时**〔观测〕。`tools/campaign_open_oracle.py` 从原版 Linux 连接、建人，
//!    逐关执行 `0x499740`、两个闭包和 `0x46f690`。21 条分支都在现有房间中设置玩家、
//!    靶子或 Bot、模式与回合限制。`0x466e10` 的 5 是每张地形的布阵次数，耗尽后
//!    重新生成地形。`level_4` 有连续 60 次拒绝的样本。详见 `docs/10-campaign.md` §5。
//! 6. **布局谓词**〔观测〕。按关卡检查斜率、直线上的障碍、横坐标及有向路径，
//!    `level_3` 无条件通过。两份夹具分别保留完整开场和控制路径输入的单独闭包调用。
//!    各关各自构造两个闭包。共用的 `CampaignSetup`、`CampaignLayout`、`TargetAttempt` 为按调用关系抽取的辅助类型〔推断〕。
//!
//! ## 归属边界
//!
//! `GraphwarLevelManager::new`（`0x4ad380`）没有独立 Location 锚。这里的 [`LEVELS`] 是描述与模式的
//! 静态视图。弹窗回合上限另见 `graphwar_campaign_control::CampaignLevel::popup_turn_limit`。
//! 存档函数 `0x417ef0` / `0x418170` / `0x4183b0` 与 CampaignControl 的对应关系见该模块，
//! 这里保留兼容查询。静态视图的源码分组属推断。
```

## Item & Inline Reverse-Engineering Comments

### `L71–L73`

```rust
// ---------------------------------------------------------------------------
// 1. 40 个函数的角色分类
// ---------------------------------------------------------------------------
```

### `L75–L77` — enum Role

```rust
/// 一个可归属函数在本模块里扮演的角色。
///
/// 四个变体的判据都是**调用形态**（谁调它、它的实参里放了什么），不是函数名猜测。
```

### `L80` — `enum Role`

```rust
/// 关卡命令分派：`level_<n>` 字符串 → 该关开场臂（`0x499740`，8 关分支体内联在这里）。
```

### `L82` — `enum Role`

```rust
/// 一关的开场臂：调 `0x466d20` 并设置模式/队伍/回合。
```

### `L84` — `enum Role`

```rust
/// 障碍生成预设闭包（`FnMut`），作为 `0x466d20` 的第 3 个实参（`rdx`）。
```

### `L86–L87` — `enum Role`

```rust
/// 同一次调用的另一个闭包（第 5 个实参 `r8`）：**返回 bool 的谓词**（观测）。
/// 根据本关约束接受布局或让生成器重新布阵，见模块文档。
```

### `L91` — struct FunctionEntry

```rust
/// 一个可归属函数的登记项。`addr` 是 ELF 虚地址（Ghidra/REA 地址 = 它 + `0x100000`）。
```

### `L96` — `struct FunctionEntry`

```rust
/// 该函数服务的关卡下标（0 基）。分派函数为 `None`。
```

### `L100–L102` — const FUNCTIONS: [FunctionEntry; 40] = [

```rust
/// 本模块的 40 个可归属函数（`fixtures/module_funcs.tsv` 的观测层，地址已逐个核对）。
///
/// 顺序 = 模块内的地址顺序，便于与 `objdump -d` 对照。
```

### `L104`

```rust
// 1 个分派函数；21 关里 0/1/2/3/10/11/12/13 这 8 关的分支体内联在它里面。
```

### `L147` — const LEVEL_COUNT: usize = 21

```rust
/// 关卡数：构造函数的 21 次插入（另有两处独立证据，见 `docs/10` §5）。
```

### `L150` — const MAX_LEVEL_INDEX: u32 = 20

```rust
/// 最后一个关卡下标（0 基）＝ 20。`0x418820` 里 `cmp ebp, 0x14` 的立即数。
```

### `L153–L155`

```rust
// ---------------------------------------------------------------------------
// 2. 每关的 4 个模式字节（`+0x38..+0x3b`）
// ---------------------------------------------------------------------------
```

### `L157–L160`

```rust
// 三个模式枚举**不再在本模块重复定义**（T66 收敛，`docs/06-verification.md` (6-117)）：
// 原版每个模式枚举只有**一个** serde 实现（T56 `docs/06-verification.md` (6-109.4) 逐位），
// 规范位置是 `graphwar_mode_manager`（`AxisMode`/`FunctionMode`）与 `graphwar_turn_manager`（`TurnMode`）。
// 这里保留 `pub use`，本模块的 `LevelModes` 与 21 关 `SETUPS` 表继续用同名类型（调用方零改动）。
```

### `L164` — struct LevelModes

```rust
/// 一关的 4 个模式字节。
```

### `L170–L175` — `struct LevelModes`

```rust
/// `+0x3b`。21/21 恒为 `5`。
///
/// **逐位**（2026-11-07 升档）：判为"时间档 5 = `TimerInf`"。
/// 直接证据：`graphwar_setup_control` 的时间档名字表第 11 项就是字面量 `"TimerInf"`
/// （`docs/10 §7` 第 6 条 + `docs/16 §16.1` 的逐字节复核），而判别值 5 与它同表对齐。
/// 旁证：运行时 `TimeModeInfo` 21/21 都是 `TimerInf`（同向）。
```

### `L179` — const TIME_BYTE_ALL_LEVELS: u8 = 0x05

```rust
/// `+0x3b` 在 21 关里的取值（`mov dword ptr [rsp + 0x58], 0x0503_0000` 的最高字节）。
```

### `L182–L184`

```rust
// ---------------------------------------------------------------------------
// 3. 21 关的 UI 记录（`GraphwarLevelManager::new`，`0x4ad380`）
// ---------------------------------------------------------------------------
```

### `L186–L189` — struct LevelInfo

```rust
/// 供下标访问的静态记录。
///
/// 弹窗记录另含 `+0x30..+0x38` 的回合上限，见 CampaignLevel::popup_turn_limit。
/// `level_10` 的弹窗给 4，实战给 6。此处仅列静态标题、描述与模式。
```

### `L193` — `struct LevelInfo`

```rust
/// 0 基下标，同时是 `level_<index>` 与 `Level <index>` 里的数字。
```

### `L195` — `struct LevelInfo`

```rust
/// 存档/命令分派用的键：`level_0` … `level_20`。
```

### `L197` — `struct LevelInfo`

```rust
/// 界面标题：`Level 0` … `Level 20`（21/21 逐字节精确）。
```

### `L199` — `struct LevelInfo`

```rust
/// 关卡描述原文（`.rodata`，未做任何改写；第 16 关的 `writting` 是原版自带的拼写）。
```

### `L201–L202` — `struct LevelInfo`

```rust
/// 该分支里 `mov qword ptr [rsp + 0x38], <len>` 的立即数。
/// 它与 `description.len()` 相等是 21/21 的**逐位**检查（见 `tests/`）。
```

### `L216–L220` — const LEVELS: [LevelInfo; LEVEL_COUNT] = [

```rust
/// 21 关的 UI 记录，按关卡下标排列。
///
/// 键与标题的构造点逐关可查（`docs/10` §2 的表；两种编码：0–9 两条 `mov dword`，
/// 10–20 一条 `movabs`）。描述串在 `.rodata` 的首地址：`0x1c21b1`、`0x1c21d9`、…、`0x1c277a`
/// （第 9 关例外，在 `0x1bcaa0`）。
```

### `L392` — fn level_info(index: usize) -> Option<&'static LevelInfo>

```rust
/// `level_info()` 的下标访问。越界返回 `None`。
```

### `L397–L401` — fn level_by_key(key: &str) -> Option<&'static LevelInfo>

```rust
/// 用键（`level_<n>`）反查关卡。原版是字符串 `match`（`0x499740` 里的 7/8 字节比较）。
///
/// ⚠️ 这里**按整串相等**比较：`level_2\n` 不会命中。原版也是逐字节比对，
/// 但它的"7 字节键 / 8 字节键"两条比较链的**完整**等价性我只按 `docs/10` §6 的表核过，
/// 没有把 21 条比较指令逐条映到本函数（标 **观测**）。
```

### `L406–L408`

```rust
// ---------------------------------------------------------------------------
// 4. 21 关的开局参数（开场臂 + 闭包表）
// ---------------------------------------------------------------------------
```

### `L410–L416` — enum ObstaclePreset

```rust
/// 障碍生成预设。三类本体在二进制里是**不同的函数**（`docs/11` §1/§4.5）。
///
/// * [`ObstaclePreset::None`] —— `0x49e570` / `0x49eab0` / `0x4a93e0`：只调
///   `reset_mask`（`0x3f19a0`），**不**放障碍；
/// * [`ObstaclePreset::CentreSingle`] —— `0x49f1c0` / `0x49f370` / `0x4a5e80`：
///   `reset_mask` → `u = (next_u64 >> 11)·2^-53` → `place_obstacle(原点, u*5.0 + 3.0)`；
/// * [`ObstaclePreset::Scatter`] —— 四个复用的闭包，递增弱引用，设置 `esi = min_count` 后尾跳到 `0x466c40`。
```

### `L419` — `enum ObstaclePreset`

```rust
/// 无障碍（掩膜仍然会被重置）。
```

### `L421` — `enum ObstaclePreset`

```rust
/// 中心单障碍：位置恒 `(0.0, 0.0)`，半径 `u*5.0 + 3.0 ∈ [3, 8)`。
```

### `L423` — `enum ObstaclePreset`

```rust
/// 随机散布：个数 `trunc(N(0,1)*7 + 15)`，被 `min_count` 抬高（下界，不是定值）。
```

### `L427` — struct LevelSetup

```rust
/// 一关的开局参数。
```

### `L430–L431` — `struct LevelSetup`

```rust
/// 该关开场臂的入口（`level_<n>` 分派跳到的地方）。8 关的臂内联在 `0x499740` 里，
/// 那些下标给的是**臂的起始地址**（不是函数入口，因为它们不是独立函数）。
```

### `L433` — `struct LevelSetup`

```rust
/// 障碍预设闭包（`FnMut`）的入口地址。散布式闭包尾调用 `0x466c40`。
```

### `L436–L438` — `struct LevelSetup`

```rust
/// 布局验收闭包的入口。几何条件和路径表查询见 CampaignLayout。
///
/// 第 3 关的 `0x49f360` 是 `mov al, 1; ret`，3 B FDE，捕获为空。
```

### `L440` — `struct LevelSetup`

```rust
/// `0x476320(mgr, player, N)` 的 `edx` 立即数 = 该关我方士兵数。
```

### `L442` — `struct LevelSetup`

```rust
/// `0x46f310(team)` 的调用次数 = 该关目标数。
```

### `L444–L447` — `struct LevelSetup`

```rust
/// `bot_added_event` 载荷第 3 个 u32 = Bot 难度值；`None` = 该关没有对手。
///
/// 取值 `3/25/50/100/250` 表示代数上限，`level_11` 的 50 属于 26..=100 档。
/// 见 `docs/13-ai.md` §1。
```

### `L449–L451` — `struct LevelSetup`

```rust
/// `turn_limit_info` 载荷 `(1, N)` 的 `N`；`None` = 无上限。
///
/// 首字是 Option 判别值。0x5041b0 解码 None / Some(0)，0x475a5e 从 GSM+200 读取。
```

### `L453–L456` — `struct LevelSetup`

```rust
/// 部分击中靶子回合末全部复原开关（C-04 三平台逐位裁决）。
///
/// 仅第 6 / 8 / 10 / 13 / 17 关由对应开场臂写为 `true`，其余 16 关保留构造默认值 `false`；
/// 详见 `fixtures/windows_campaign_target_reset.json` 与 `C04_TARGET_RESET_FLAGS`。
```

### `L460–L462` — struct CampaignLayout<'a>

```rust
// ---------------------------------------------------------------------------
/// 〔观测〕0x46716a 调用第二个闭包。保留原表顺序，尤其是第一个靶子和最靠左
/// 的靶子可能不同。每次调用重新取位置和路径。各入口见 level_setup_anchors.tsv。
```

### `L471` — fn reaches(
- Scope: `impl CampaignLayout<'_>`

```rust
/// 路径表缺少整行时保留 None。0x4a104f 和 0x4a417c 对缺行的处理不同。
```

### `L482–L483` — fn blocked(
- Scope: `impl CampaignLayout<'_>`

```rust
/// 0x8870b0 规一化方向，长度为零时保留原分量。每次先走 0.05 再探测，
/// 探测后才比较 x，所以会取到第一个越过靶子横坐标的点。上限 1000 个点。
```

### `L515` — `impl CampaignLayout<'_> > fn slope(&self, mut position: impl FnMut(u32) -> [f64; 2]) -> bool`

```rust
// 0x49e7a8..0x49e7df，0x49e9d8，0x4a9308。相等和 NaN 都不通过。
```

### `L535` — `impl CampaignLayout<'_>`

```rust
// 0x4a6253 命中就返回，不求路径。其余三关走完整段，再调用 0x467530。
```

### `L562` — `impl CampaignLayout<'_>`

```rust
// 0x4a201c..0x4a2024 严格比较，等横坐标时保留先遇到的那个。
```

### `L574` — `impl CampaignLayout<'_>`

```rust
// 0x4a4064..0x4a417c 只查首靶的行，目标集合包含它自己。
```

### `L585–L586` — `impl CampaignLayout<'_> > fn versus(`

```rust
// 0x4a0f5e / 0x4a125a。每个射手重查一次对手，即使路径表为空。
// 当前行未包含目标时只退出内层循环。
```

### `L599` — fn accepts<P>(
- Scope: `impl CampaignLayout<'_>`

```rust
// 单独执行原版闭包的夹具只有关号与本次布局。实机分派在各开场臂里。
```

### `L650` — struct TargetAttempt<'a>

```rust
// 以下数据只在一次验收内有效。每次重排后重新取表，尤其不能缓存上一轮的路径。
```

### `L709` — `fn versus(`

```rust
// 0x4a0de5 开始共享借用，0x4a0e1a 先计算路径，0x4a0e72 再查己方。
```

### `L716–L735`

```rust
// 4a. 21 关的开场臂 = 原版的 21 个 `setup_level_N`（**每个都有自己的函数边界**）
// ---------------------------------------------------------------------------
//
// 这一段替换掉了旧形态「一张 `SETUPS` 数据表 + 一个 `level_setup(index)`」—— 旧形态把原版
// **整个函数族压没了**（T38 `docs/06-verification.md` (6-87)：本模块 gap 31/40，几乎全是 `setup_level_N`）。
//
// ## 原版结构（证据见 `fixtures/level_setup_anchors.tsv`，逐地址可复算）
//
// * **21 个 `GraphwarLevelManager::setup_level_N`** + **1 个分派 `setup_level`**（`0x499740`）。
// * 其中 **13 个是独立函数**（自己一条 `.eh_frame` FDE + 自己一组 `panic::Location` 锚）：
//   关卡 4/5/6/7/8/9/14/15/16/17/18/19/20。分派用 **`jmp` 尾跳**进它们。
// * 另 **8 个没有独立指令范围**：关卡 0/1/2/3/10/11/12/13 的体被内联进 `setup_level`，
//   臂起点分别是 `0x499957` / `0x49a3f2` / `0x49af3c` / `0x49bb63` /
//   `0x499e1e` / `0x49a924` / `0x49b472` / `0x49bf41`。它们**在源码里仍然是独立函数**
//   （Windows early2026 构建有独立符号），所以这里照样给独立 `fn`，并在每个函数的文档里
//   写明「本构建内联了它、臂区间在哪」。
// * 每关先用连接号查已有玩家，按关卡分别修改队伍、编制、模式和回合上限，
//   经 0x466d20 的两个闭包完成地形与位置判定，最后调用 0x46f690。
// * SETUPS 提供静态参数查询，21 个函数执行各自的设置次序。公共代码抽取在
//   CampaignSetup 中，分组属推断，四至七次 process_events 的边界来自原版轨迹。
```

### `L737–L738` — struct CampaignSetup<'a>

```rust
/// 0x452400..0x452419 传给 0x499740 的借用。选色、地形、布阵和回合洗牌
/// 依次消耗服务线程上的随机流。测试可以按队列设置相同的起点。
```

### `L754–L755` — fn prepare_player(&mut self, index: usize) -> Option<u32>
- Scope: `impl CampaignSetup<'_>`

```rust
/// 0x499afe..0x499b19 从请求连接名下取第一个玩家。每一阶段都在
/// 0x3d3630 清空队列，减员的 EntityRemoved 要在布局前完成。
```

### `L783–L784` — fn add_bot(&mut self, config: LevelSetup) -> Option<u32>
- Scope: `impl CampaignSetup<'_>`

```rust
/// 0x4a07f9 调用 request_new_player。0x4a080c、0x4a0851、0x4a08a6、
/// 0x4a08e2 分别派发分配、指定队伍、BotAdded、配置士兵四批事件。
```

### `L835` — struct GraphwarLevelManager

```rust
/// 关卡元数据表。Linux 0x499740 的开局分派不借用这张表。
```

### `L841–L856` — fn setup_level(
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡命令分派（原版 `GraphwarLevelManager::setup_level`）。
///
/// * **入口 `0x499740`**，FDE `0x499740..0x49e56a`（**20010 B**）。这是本模块唯一一条
///   把 21 个关卡键分派出去的函数，调用者只有 1 处（`0x452419`，在
///   FDE `0x4500c0..0x453a59` 里）。
/// * 二进制形状（`objdump` 直接可读）：先按**键长度**分 `7` / `8` 两支
///   （`cmp $0x7,%rsi` @`0x499763`、`cmp $0x8,%rsi` @`0x499759`），再逐字节比
///   `level_<n>`（`.rodata` 里那 21 个字面量，立即数如 `0x305f6c65` = `el_0`）；
///   命中后**分两种落法**：
///   - **8 关的体被内联进来** —— `je 0x499957`(关 0) / `0x499e1e`(关 10) / `0x49a3f2`(关 1) /
///     `0x49a924`(关 11) / `0x49af3c`(关 2) / `0x49b472`(关 12) / `0x49bb63`(关 3) /
///     `0x49bf41`(关 13)，这 8 条臂里各有**恰好一条** `call 0x466d20`；
///   - **13 关是独立函数，用 `jmp` 尾跳**（`0x49c688`→`0x49f510`(关 4) … `0x49ca64`→`0x4ab500`(关 19)，
///     另 `0x499860`→`0x4a43a0`(关 9)、`0x499952`→`0x4ac440`(关 20) 在跳表前段）。
///     ⚠️ 是 `jmp` 不是 `call` —— 用 `grep 'call <vaddr>'` 找调用者会得出「没人调用」的错结论。
/// * 返回值供调用方判断是否已开局。原版没有使用返回值。
```

### `L897–L917` — fn setup_level_0(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 0 的开场臂（原版 `GraphwarLevelManager::setup_level_0`）。
///
/// ⚠️ **本函数在 Linux 2.0.60 构建里没有自己的指令范围**：体被内联进了
/// [`Self::setup_level`]（`0x499740`），臂起点 `0x499957`、臂跨度 `0x499957..0x499e1e`（1223 B）。
/// 三条证据：① `setup_level` 体内**恰好 8 条** `call 0x466d20`，本关那条在 `0x499db5`；
/// ② 臂内 `borrow_mut` / `unwrap` 的 panic 跳转落在 `121:37`… 那组 Location 上（见下表）；
/// ③ Windows early2026 构建里它是**独立符号**（`fixtures/name_to_addr_v2.tsv`「跨版本锚」）。
/// ⇒ 源码结构上它是独立函数，**函数边界按源码还原、不按某一次构建的机器码**。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `121..169`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x499db5`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x49997f`、Player@`0x4999a6`、Team@`0x4999ce`、Mode@`0x4999f6`、Target@`0x499a1e`、Soldier@`0x499a46`、PlanePos@`0x499a6e` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `None`：闭包 `setup_level_0::{{closure}}` `0x49e570`（`0x49e570..0x49e649`（**217 B**），源行 148-149），**只 `reset_mask` 不放障碍** |
/// | 第二闭包 | `setup_level_0::{{closure}}` `0x49e650` `0x49e650..0x49e87a`（**554 B**），源行 `153-161` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 1 / 无 / 无上限（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 0 行。
```

### `L943–L963` — fn setup_level_1(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 1 的开场臂（原版 `GraphwarLevelManager::setup_level_1`）。
///
/// ⚠️ **本函数在 Linux 2.0.60 构建里没有自己的指令范围**：体被内联进了
/// [`Self::setup_level`]（`0x499740`），臂起点 `0x49a3f2`、臂跨度 `0x49a3f2..0x49a924`（1330 B）。
/// 三条证据：① `setup_level` 体内**恰好 8 条** `call 0x466d20`，本关那条在 `0x49a8bb`；
/// ② 臂内 `borrow_mut` / `unwrap` 的 panic 跳转落在 `190:37`… 那组 Location 上（见下表）；
/// ③ Windows early2026 构建里它是**独立符号**（`fixtures/name_to_addr_v2.tsv`「跨版本锚」）。
/// ⇒ 源码结构上它是独立函数，**函数边界按源码还原、不按某一次构建的机器码**。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `190..239`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x49a8bb`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x49a41a`、Player@`0x49a441`、Team@`0x49a469`、Mode@`0x49a491`、Target@`0x49a4b9`、Soldier@`0x49a4e1`、PlanePos@`0x49a509` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `None`：闭包 `setup_level_1::{{closure}}` `0x49eab0`（`0x49eab0..0x49eb89`（**217 B**），源行 218-219），**只 `reset_mask` 不放障碍** |
/// | 第二闭包 | `setup_level_1::{{closure}}` `0x49e880` `0x49e880..0x49eaaa`（**554 B**），源行 `223-231` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 1 / 无 / 5（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 1 行。
```

### `L992–L1012` — fn setup_level_2(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 2 的开场臂（原版 `GraphwarLevelManager::setup_level_2`）。
///
/// ⚠️ **本函数在 Linux 2.0.60 构建里没有自己的指令范围**：体被内联进了
/// [`Self::setup_level`]（`0x499740`），臂起点 `0x49af3c`、臂跨度 `0x49af3c..0x49b472`（1334 B）。
/// 三条证据：① `setup_level` 体内**恰好 8 条** `call 0x466d20`，本关那条在 `0x49b409`；
/// ② 臂内 `borrow_mut` / `unwrap` 的 panic 跳转落在 `258:37`… 那组 Location 上（见下表）；
/// ③ Windows early2026 构建里它是**独立符号**（`fixtures/name_to_addr_v2.tsv`「跨版本锚」）。
/// ⇒ 源码结构上它是独立函数，**函数边界按源码还原、不按某一次构建的机器码**。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `258..332`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x49b409`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x49af64`、Player@`0x49af8b`、Team@`0x49afb3`、Mode@`0x49afdb`、Target@`0x49b003`、Soldier@`0x49b02b`、PlanePos@`0x49b053` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `CentreSingle`：闭包 `setup_level_2::{{closure}}` `0x49f1c0`（`0x49f1c0..0x49f351`（**401 B**），源行 286-289），`reset_mask` → `place_obstacle(原点, u*5.0+3.0)` |
/// | 第二闭包 | `setup_level_2::{{closure}}` `0x49eb90` `0x49eb90..0x49f1ba`（**1578 B**），源行 `293-310` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 1 / 无 / 5（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 2 行。
```

### `L1044–L1064` — fn setup_level_3(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 3 的开场臂（原版 `GraphwarLevelManager::setup_level_3`）。
///
/// ⚠️ **本函数在 Linux 2.0.60 构建里没有自己的指令范围**：体被内联进了
/// [`Self::setup_level`]（`0x499740`），臂起点 `0x49bb63`、臂跨度 `0x49bb63..0x49bf41`（990 B）。
/// 三条证据：① `setup_level` 体内**恰好 8 条** `call 0x466d20`，本关那条在 `0x49beee`；
/// ② 臂内 `borrow_mut` / `unwrap` 的 panic 跳转落在 `352:37`… 那组 Location 上（见下表）；
/// ③ Windows early2026 构建里它是**独立符号**（`fixtures/name_to_addr_v2.tsv`「跨版本锚」）。
/// ⇒ 源码结构上它是独立函数，**函数边界按源码还原、不按某一次构建的机器码**。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `352..390`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x49beee`（本关**唯一**一次） |
/// | 模块 getter | 4 次：GameState@`0x49bb8b`、Player@`0x49bbb3`、Team@`0x49bbdb`、Mode@`0x49bc03` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `CentreSingle`：闭包 `setup_level_3::{{closure}}` `0x49f370`（`0x49f370..0x49f501`（**401 B**），源行 379-382），`reset_mask` → `place_obstacle(原点, u*5.0+3.0)` |
/// | 第二闭包 | `setup_level_3::{{closure}}` `0x49f360` `0x49f360..0x49f363`（3 B FDE），无行号，恒为真 |
/// | 士兵 / 靶子 / Bot / 回合上限 | 2 / 3 / 无 / 10（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 3 行。
```

### `L1092–L1108` — fn setup_level_4(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 4 的开场臂（原版 `GraphwarLevelManager::setup_level_4`）。
///
/// * **入口 `0x49f510`**，FDE `0x49f510..0x49fe72`（**2402 B**）；原版源行 `src/graphwar_level_manager.rs:409..483`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `409..483`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x49f9f3`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x49f54e`、Player@`0x49f576`、Team@`0x49f59e`、Mode@`0x49f5c6`、Target@`0x49f5ee`、Soldier@`0x49f616`、PlanePos@`0x49f63e` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:15}`：闭包 `0x49fe80`（24 B FDE），递增弱引用，`mov esi, 15` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_4::{{closure}}` `0x49fea0` `0x49fea0..0x4a04cf`（**1583 B**），源行 `441-458` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 1 / 无 / 10（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 4 行。
```

### `L1140–L1156` — fn setup_level_5(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 5 的开场臂（原版 `GraphwarLevelManager::setup_level_5`）。
///
/// * **入口 `0x4a04d0`**，FDE `0x4a04d0..0x4a0da2`（**2258 B**）；原版源行 `src/graphwar_level_manager.rs:501..561`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `501..561`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4a09eb`（本关**唯一**一次） |
/// | 模块 getter | 5 次：GameState@`0x4a050d`、Player@`0x4a0535`、Team@`0x4a055d`、Mode@`0x4a0585`、Soldier@`0x4a05ad` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:5}`：闭包 `0x4a12f0`（24 B FDE），递增弱引用，`mov esi, 5` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_5::{{closure}}` `0x4a0db0` `0x4a0db0..0x4a12ec`（**1340 B**），源行 `540` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 2 / 0 / 3 / 无上限（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 5 行。
```

### `L1182–L1198` — fn setup_level_6(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 6 的开场臂（原版 `GraphwarLevelManager::setup_level_6`）。
///
/// * **入口 `0x4a1310`**，FDE `0x4a1310..0x4a1cce`（**2494 B**）；原版源行 `src/graphwar_level_manager.rs:581..671`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `581..671`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4a1835`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x4a134e`、Player@`0x4a1376`、Team@`0x4a139e`、Mode@`0x4a13c6`、Target@`0x4a13ee`、Soldier@`0x4a1416`、PlanePos@`0x4a143e` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:10}`：闭包 `0x4a2410`（24 B FDE），递增弱引用，`mov esi, 10` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_6::{{closure}}` `0x4a1cd0` `0x4a1cd0..0x4a2405`（**1845 B**），源行 `615-639` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 2 / 无 / 6（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 6 行。
```

### `L1230–L1246` — fn setup_level_7(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 7 的开场臂（原版 `GraphwarLevelManager::setup_level_7`）。
///
/// * **入口 `0x4a2430`**，FDE `0x4a2430..0x4a2d92`（**2402 B**）；原版源行 `src/graphwar_level_manager.rs:689..763`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `689..763`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4a2913`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x4a246e`、Player@`0x4a2496`、Team@`0x4a24be`、Mode@`0x4a24e6`、Target@`0x4a250e`、Soldier@`0x4a2536`、PlanePos@`0x4a255e` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:6}`：闭包 `0x4a2da0`（24 B FDE），递增弱引用，`mov esi, 6` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_7::{{closure}}` `0x4a2dc0` `0x4a2dc0..0x4a33ef`（**1583 B**），源行 `721-738` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 1 / 无 / 1（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 7 行。
```

### `L1278–L1294` — fn setup_level_8(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 8 的开场臂（原版 `GraphwarLevelManager::setup_level_8`）。
///
/// * **入口 `0x4a33f0`**，FDE `0x4a33f0..0x4a3de4`（**2548 B**）；原版源行 `src/graphwar_level_manager.rs:782..861`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `782..861`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4a3940`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x4a342e`、Player@`0x4a3456`、Team@`0x4a347e`、Mode@`0x4a34a6`、Target@`0x4a34ce`、Soldier@`0x4a34f6`、PlanePos@`0x4a351e` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:10}`：闭包 `0x4a2410`（24 B FDE），递增弱引用，`mov esi, 10` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_8::{{closure}}` `0x4a3df0` `0x4a3df0..0x4a439b`（**1451 B**），源行 `817-824` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 3 / 无 / 6（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 8 行。
```

### `L1326–L1342` — fn setup_level_9(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 9 的开场臂（原版 `GraphwarLevelManager::setup_level_9`）。
///
/// * **入口 `0x4a43a0`**，FDE `0x4a43a0..0x4a4c72`（**2258 B**）；原版源行 `src/graphwar_level_manager.rs:879..939`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `879..939`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4a48bb`（本关**唯一**一次） |
/// | 模块 getter | 5 次：GameState@`0x4a43dd`、Player@`0x4a4405`、Team@`0x4a442d`、Mode@`0x4a4455`、Soldier@`0x4a447d` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:5}`：闭包 `0x4a12f0`（24 B FDE），递增弱引用，`mov esi, 5` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_9::{{closure}}` `0x4a4c80` `0x4a4c80..0x4a51bc`（**1340 B**），源行 `918` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 3 / 0 / 25 / 无上限（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 9 行。
```

### `L1368–L1388` — fn setup_level_10(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 10 的开场臂（原版 `GraphwarLevelManager::setup_level_10`）。
///
/// ⚠️ **本函数在 Linux 2.0.60 构建里没有自己的指令范围**：体被内联进了
/// [`Self::setup_level`]（`0x499740`），臂起点 `0x499e1e`、臂跨度 `0x499e1e..0x49a3f2`（1492 B）。
/// 三条证据：① `setup_level` 体内**恰好 8 条** `call 0x466d20`，本关那条在 `0x49a389`；
/// ② 臂内 `borrow_mut` / `unwrap` 的 panic 跳转落在 `959:37`… 那组 Location 上（见下表）；
/// ③ Windows early2026 构建里它是**独立符号**（`fixtures/name_to_addr_v2.tsv`「跨版本锚」）。
/// ⇒ 源码结构上它是独立函数，**函数边界按源码还原、不按某一次构建的机器码**。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `959..1039`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x49a389`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x499e46`、Player@`0x499e6d`、Team@`0x499e95`、Mode@`0x499ebd`、Target@`0x499ee5`、Soldier@`0x499f0d`、PlanePos@`0x499f35` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:10}`：闭包 `0x4a2410`（24 B FDE），递增弱引用，`mov esi, 10` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_10::{{closure}}` `0x4a5390` `0x4a5390..0x4a593b`（**1451 B**），源行 `995-1002` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 2 / 无 / 6（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 10 行。
```

### `L1423–L1443` — fn setup_level_11(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 11 的开场臂（原版 `GraphwarLevelManager::setup_level_11`）。
///
/// ⚠️ **本函数在 Linux 2.0.60 构建里没有自己的指令范围**：体被内联进了
/// [`Self::setup_level`]（`0x499740`），臂起点 `0x49a924`、臂跨度 `0x49a924..0x49af3c`（1560 B）。
/// 三条证据：① `setup_level` 体内**恰好 8 条** `call 0x466d20`，本关那条在 `0x49aed2`；
/// ② 臂内 `borrow_mut` / `unwrap` 的 panic 跳转落在 `1057:37`… 那组 Location 上（见下表）；
/// ③ Windows early2026 构建里它是**独立符号**（`fixtures/name_to_addr_v2.tsv`「跨版本锚」）。
/// ⇒ 源码结构上它是独立函数，**函数边界按源码还原、不按某一次构建的机器码**。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `1057..1120`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x49aed2`（本关**唯一**一次） |
/// | 模块 getter | 6 次：GameState@`0x49a94c`、Player@`0x49a974`、Team@`0x49a99c`、Mode@`0x49a9c4`、Turn@`0x49a9ec`、Soldier@`0x49aa14` |
/// | 回合模式 | `call 0x462d20` @`0x49ae2b`（`GraphwarTurnManager::set_turn_mode`）—— 本关是**同时回合** |
/// | 障碍预设 | `Scatter{min_count:5}`：闭包 `0x4a12f0`（24 B FDE），递增弱引用，`mov esi, 5` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_11::{{closure}}` `0x4a5940` `0x4a5940..0x4a5e7c`（**1340 B**），源行 `1099` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 3 / 0 / 50 / 无上限（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 11 行。
```

### `L1475–L1495` — fn setup_level_12(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 12 的开场臂（原版 `GraphwarLevelManager::setup_level_12`）。
///
/// ⚠️ **本函数在 Linux 2.0.60 构建里没有自己的指令范围**：体被内联进了
/// [`Self::setup_level`]（`0x499740`），臂起点 `0x49b472`、臂跨度 `0x49b472..0x49bb63`（1777 B）。
/// 三条证据：① `setup_level` 体内**恰好 8 条** `call 0x466d20`，本关那条在 `0x49b9a6`；
/// ② 臂内 `borrow_mut` / `unwrap` 的 panic 跳转落在 `1139:37`… 那组 Location 上（见下表）；
/// ③ Windows early2026 构建里它是**独立符号**（`fixtures/name_to_addr_v2.tsv`「跨版本锚」）。
/// ⇒ 源码结构上它是独立函数，**函数边界按源码还原、不按某一次构建的机器码**。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `1139..1204`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x49b9a6`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x49b49a`、Player@`0x49b4c1`、Team@`0x49b4e9`、Mode@`0x49b511`、Target@`0x49b539`、Soldier@`0x49b561`、PlanePos@`0x49b589` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `CentreSingle`：闭包 `setup_level_12::{{closure}}` `0x4a5e80`（`0x4a5e80..0x4a6011`（**401 B**），源行 1168-1171），`reset_mask` → `place_obstacle(原点, u*5.0+3.0)` |
/// | 第二闭包 | `setup_level_12::{{closure}}` `0x4a6020` `0x4a6020..0x4a63cb`（**939 B**），源行 `1175-1191` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 1 / 无 / 5（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 12 行。
```

### `L1530–L1550` — fn setup_level_13(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 13 的开场臂（原版 `GraphwarLevelManager::setup_level_13`）。
///
/// ⚠️ **本函数在 Linux 2.0.60 构建里没有自己的指令范围**：体被内联进了
/// [`Self::setup_level`]（`0x499740`），臂起点 `0x49bf41`、臂跨度 `0x49bf41..0x49c688`（1863 B）。
/// 三条证据：① `setup_level` 体内**恰好 8 条** `call 0x466d20`，本关那条在 `0x49c4b5`；
/// ② 臂内 `borrow_mut` / `unwrap` 的 panic 跳转落在 `1223:37`… 那组 Location 上（见下表）；
/// ③ Windows early2026 构建里它是**独立符号**（`fixtures/name_to_addr_v2.tsv`「跨版本锚」）。
/// ⇒ 源码结构上它是独立函数，**函数边界按源码还原、不按某一次构建的机器码**。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `1223..1302`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x49c4b5`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x49bf69`、Player@`0x49bf90`、Team@`0x49bfb8`、Mode@`0x49bfe0`、Target@`0x49c008`、Soldier@`0x49c030`、PlanePos@`0x49c058` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:10}`：闭包 `0x4a2410`（24 B FDE），递增弱引用，`mov esi, 10` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_13::{{closure}}` `0x4a63d0` `0x4a63d0..0x4a697b`（**1451 B**），源行 `1258-1265` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 2 / 无 / 5（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 13 行。
```

### `L1585–L1601` — fn setup_level_14(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 14 的开场臂（原版 `GraphwarLevelManager::setup_level_14`）。
///
/// * **入口 `0x4a6980`**，FDE `0x4a6980..0x4a73ae`（**2606 B**）；原版源行 `src/graphwar_level_manager.rs:1320..1383`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `1320..1383`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4a6f59`（本关**唯一**一次） |
/// | 模块 getter | 6 次：GameState@`0x4a69c0`、Player@`0x4a69e7`、Team@`0x4a6a0f`、Mode@`0x4a6a37`、Soldier@`0x4a6a5f`、Turn@`0x4a6a87` |
/// | 回合模式 | `call 0x462d20` @`0x4a6eb0`（`GraphwarTurnManager::set_turn_mode`）—— 本关是**同时回合** |
/// | 障碍预设 | `Scatter{min_count:5}`：闭包 `0x4a12f0`（24 B FDE），递增弱引用，`mov esi, 5` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_14::{{closure}}` `0x4a73b0` `0x4a73b0..0x4a78ec`（**1340 B**），源行 `1362` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 4 / 0 / 100 / 无上限（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 14 行。
```

### `L1633–L1649` — fn setup_level_15(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 15 的开场臂（原版 `GraphwarLevelManager::setup_level_15`）。
///
/// * **入口 `0x4a78f0`**，FDE `0x4a78f0..0x4a831b`（**2603 B**）；原版源行 `src/graphwar_level_manager.rs:1403..1466`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `1403..1466`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4a7ec6`（本关**唯一**一次） |
/// | 模块 getter | 6 次：GameState@`0x4a7930`、Player@`0x4a7957`、Team@`0x4a797f`、Mode@`0x4a79a7`、Soldier@`0x4a79cf`、Turn@`0x4a79f7` |
/// | 回合模式 | `call 0x462d20` @`0x4a7e1d`（`GraphwarTurnManager::set_turn_mode`）—— 本关是**同时回合** |
/// | 障碍预设 | `Scatter{min_count:10}`：闭包 `0x4a2410`（24 B FDE），递增弱引用，`mov esi, 10` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_15::{{closure}}` `0x4a8320` `0x4a8320..0x4a885c`（**1340 B**），源行 `1445` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 5 / 0 / 250 / 无上限（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 15 行。
```

### `L1681–L1697` — fn setup_level_16(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 16 的开场臂（原版 `GraphwarLevelManager::setup_level_16`）。
///
/// * **入口 `0x4a8860`**，FDE `0x4a8860..0x4a91af`（**2383 B**）；原版源行 `src/graphwar_level_manager.rs:1488..1537`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `1488..1537`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4a8d30`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x4a889e`、Player@`0x4a88c6`、Team@`0x4a88ee`、Mode@`0x4a8916`、Target@`0x4a893e`、Soldier@`0x4a8966`、PlanePos@`0x4a898e` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `None`：闭包 `setup_level_16::{{closure}}` `0x4a93e0`（`0x4a93e0..0x4a94b9`（**217 B**），源行 1516-1517），**只 `reset_mask` 不放障碍** |
/// | 第二闭包 | `setup_level_16::{{closure}}` `0x4a91b0` `0x4a91b0..0x4a93da`（**554 B**），源行 `1521-1529` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 1 / 无 / 无上限（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 16 行。
```

### `L1726–L1742` — fn setup_level_17(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 17 的开场臂（原版 `GraphwarLevelManager::setup_level_17`）。
///
/// * **入口 `0x4a94c0`**，FDE `0x4a94c0..0x4a9ef8`（**2616 B**）；原版源行 `src/graphwar_level_manager.rs:1555..1646`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `1555..1646`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4a9a3f`（本关**唯一**一次） |
/// | 模块 getter | 7 次：GameState@`0x4a94fe`、Player@`0x4a9526`、Team@`0x4a954e`、Mode@`0x4a9576`、Target@`0x4a959e`、Soldier@`0x4a95c6`、PlanePos@`0x4a95ee` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:10}`：闭包 `0x4a2410`（24 B FDE），递增弱引用，`mov esi, 10` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_17::{{closure}}` `0x4a9f00` `0x4a9f00..0x4aa635`（**1845 B**），源行 `1590-1614` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 1 / 2 / 无 / 6（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 17 行。
```

### `L1777–L1793` — fn setup_level_18(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 18 的开场臂（原版 `GraphwarLevelManager::setup_level_18`）。
///
/// * **入口 `0x4aa640`**，FDE `0x4aa640..0x4aafb2`（**2418 B**）；原版源行 `src/graphwar_level_manager.rs:1664..1725`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `1664..1725`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4aabcc`（本关**唯一**一次） |
/// | 模块 getter | 5 次：GameState@`0x4aa680`、Player@`0x4aa6a8`、Team@`0x4aa6d0`、Mode@`0x4aa6f8`、Soldier@`0x4aa720` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:10}`：闭包 `0x4a2410`（24 B FDE），递增弱引用，`mov esi, 10` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_18::{{closure}}` `0x4aafc0` `0x4aafc0..0x4ab4fc`（**1340 B**），源行 `1704` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 3 / 0 / 100 / 无上限（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 18 行。
```

### `L1822–L1838` — fn setup_level_19(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 19 的开场臂（原版 `GraphwarLevelManager::setup_level_19`）。
///
/// * **入口 `0x4ab500`**，FDE `0x4ab500..0x4abef9`（**2553 B**）；原版源行 `src/graphwar_level_manager.rs:1744..1806`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `1744..1806`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4abaea`（本关**唯一**一次） |
/// | 模块 getter | 5 次：GameState@`0x4ab540`、Player@`0x4ab568`、Team@`0x4ab590`、Mode@`0x4ab5b8`、Soldier@`0x4ab5e0` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:10}`：闭包 `0x4a2410`（24 B FDE），递增弱引用，`mov esi, 10` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_19::{{closure}}` `0x4abf00` `0x4abf00..0x4ac43c`（**1340 B**），源行 `1785` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 4 / 0 / 100 / 无上限（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 19 行。
```

### `L1870–L1886` — fn setup_level_20(room: &mut CampaignSetup) -> Option<()>
- Scope: `impl GraphwarLevelManager`

```rust
/// 关卡 20 的开场臂（原版 `GraphwarLevelManager::setup_level_20`）。
///
/// * **入口 `0x4ac440`**，FDE `0x4ac440..0x4ace39`（**2553 B**）；原版源行 `src/graphwar_level_manager.rs:1826..1888`。
/// * 被 [`Self::setup_level`] 用 **`jmp` 尾跳**进入（不是 `call`）。
///
/// | 项 | 值（可复算） |
/// |---|---|
/// | 源行锚点 | `1826..1888`（本函数自己引用的 panic Location 覆盖到的首/末行） |
/// | 开场驱动 | `call 0x466d20` @`0x4aca2a`（本关**唯一**一次） |
/// | 模块 getter | 5 次：GameState@`0x4ac480`、Player@`0x4ac4a8`、Team@`0x4ac4d0`、Mode@`0x4ac4f8`、Soldier@`0x4ac520` |
/// | 回合模式 | 没调 `0x462d20`（顺序回合，沿用默认） |
/// | 障碍预设 | `Scatter{min_count:15}`：闭包 `0x49fe80`（24 B FDE），递增弱引用，`mov esi, 15` 后尾跳至 `0x466c40` |
/// | 第二闭包 | `setup_level_20::{{closure}}` `0x4ace40` `0x4ace40..0x4ad37c`（**1340 B**），源行 `1867` |
/// | 士兵 / 靶子 / Bot / 回合上限 | 5 / 0 / 250 / 无上限（`0x476320` 的 `edx`、`0x46f310` 的调用次数、
/// `bot_added_event` 载荷、`turn_limit_info` 载荷） |
///
/// 证据档：**观测**。台账 `fixtures/level_setup_anchors.tsv` 第 20 行。
```

### `L1918–L1922` — fn setup_level_by_name(level_name: &str) -> Option<(usize, LevelSetup)>
- Scope: `impl GraphwarLevelManager`

```rust
/// 按原版关卡键名（`level_0`..`level_20`）分派，返回 `(index, LevelSetup)`。
///
/// 原版 `GraphwarLevelManager::setup_level` 以 `&str` 精确比对 21 个键名
/// （7 字节与 8 字节两条分派链），非法键名直接返回无操作。
/// 证据档：**逐位**。
```

### `L1929–L1931` — fn runtime_config(index: usize) -> Option<CampaignLevelRuntimeConfig>
- Scope: `impl GraphwarLevelManager`

```rust
/// 获取指定关卡的完整运行时配置（合并 UI 模式四元组与开场臂参数 + C-04 复原标志）。
///
/// 证据档：**逐位**（三平台 21 关逐臂核验）。
```

### `L1951` — fn runtime_config_by_name(level_name: &str) -> Option<CampaignLevelRuntimeConfig>
- Scope: `impl GraphwarLevelManager`

```rust
/// 按关卡键名（`level_0`..`level_20`）获取完整运行时配置。
```

### `L1959–L1961` — const C04_TARGET_RESET_FLAGS: [bool; LEVEL_COUNT] = [

```rust
/// C-04 三平台（Linux x86-64 / Android ARM64 / Windows x86-64）逐位一致的靶子部分命中复原开关表。
///
/// 仅索引 6 / 8 / 10 / 13 / 17 为 `true`，其余 16 关保留构造默认值 `false`。
```

### `L1967` — const C04_TARGET_RESET_LEVELS: [usize; 5] = [6, 8, 10, 13, 17]

```rust
/// 启用靶子部分命中复原的 5 个战役关索引（C-04 裁决集合）。
```

### `L1970` — struct CampaignLevelRuntimeConfig

```rust
/// 单个战役关卡的完整运行时开场配置（合并 `LEVELS` 与 `SETUPS`）。
```

### `L1986–L1995` — const SETUPS: [LevelSetup; LEVEL_COUNT] = [

```rust
/// 21 关的静态开场参数。实际动作见各关 setup_level_N。
///
/// 单元格含义与来源（与改造前一致，未改语义）：
/// * `start_fn` / `preset_fn` / `second_fn`：`.data.rel.ro` 的 21 条闭包记录
///   （`0x95a350`…`0x95deb0`，记录里 `+0x20` 是调用的槽位）；
/// * `preset` + `min_count`：预设闭包本体（见 [`ObstaclePreset`]）；
/// * `soldiers` / `targets` / `bot` / `turn_limit`：开场臂里的立即数与调用次数。
///
/// 复算方式：`python3 tools/campaign_params.py`（需要仓库根目录的原版 `.so`）。
/// 交叉验证：385 份回放的运行时事件，21/21 一致（`docs/10` §4）。
```

### `L2020` — fn level_setup(index: usize) -> Option<&'static LevelSetup>

```rust
/// 一关的静态开局参数。
```

### `L2025–L2027`

```rust
// ---------------------------------------------------------------------------
// 5. 障碍生成的分派（预设闭包的等价实现）
// ---------------------------------------------------------------------------
```

### `L2029–L2039` — fn generate_obstacles(index: usize, next: &mut dyn FnMut() -> u64) -> Option<Vec<Obstacle>...

```rust
/// 按关卡跑一次障碍生成，等价于 `0x466d20` 调预设闭包（`vtable+0x20`）那一步。
///
/// 三个生产者的公式与常量在 `graphwar_level_generator` 里已逐位复现
/// （`docs/11` §5.2：13/13 个障碍的 `x/y/r` `to_bits()` 全等），
/// 本函数只负责**按关选哪个生产者** —— 这一层也是**逐位**的：
/// 三个 `CentreSingle` 的本体（`0x49f1c0`/`0x49f370`/`0x4a5e80`）算法逐字相同
/// （`reset_mask` → `place_obstacle(原点, u*5.0+3.0)`），四个散布形参的 `esi`
/// 立即数分别是 `15/5/10/6`。
///
/// ⚠️ 原版在这一步（以及散布式本体）里还会 `reset_mask`（`0x3f19a0`）。掩膜属于
/// `graphwar_obstacle_manager`，本函数不做 —— 调用方必须自己重置。
```

### `L2049–L2062`

```rust
// ---------------------------------------------------------------------------
// 6. `campaign.save`：读 / 解析 / 写的判定
// ---------------------------------------------------------------------------
//
// 三个函数的地址与形状（**逐位**，`objdump -d` 可直接复核）：
//
//   读     `0x418170`  `open("user://campaign.save", 20, mode=1)`（`0x418190`）→ 整文件进 String
//                      → `call 0x417ef0(ptr, len)`（`0x418234`）→ `(ok, value)`；
//                      打开失败走 `0x4182e9` 的 `xor ebx, ebx` ⇒ 返回 `(0, 0)`
//   解析   `0x417ef0`  `split('_')` 取最后一段（分隔符字节在 `0x1bfe27`，长度 1）
//                      → `parse::<u32>()`；失败 `ok = 0`
//   写判定 `0x4183b0`  先读旧值（`0x4183e6` mode=1）再比：`cmp ebp, edx; jbe <不写>`（`0x4185b3`）；
//                      写路径 `0x4185b7` → `open(mode=2)` @`0x41860f` → `store_string` @`0x418647`
//                      → 重新解析刚写的串、`inc edx`、`call 0x418820(self, n+1)` @`0x4186d9`
```

### `L2064` — const CAMPAIGN_SAVE_PATH: &str = "user://campaign.save"

```rust
/// `campaign.save` 的路径常量（`.rodata 0x1bfe28`，长度 `0x14` = 20）。
```

### `L2067–L2074` — fn parse_level_key(text: &str) -> Option<u32>

```rust
/// 解析 `level_<n>`（`0x417ef0` 的等价实现）。
///
/// 语义：取**最后一个** `_` 之后的部分，当十进制 `u32` 解析。
/// 所以 `level_20` → `Some(20)`、`level_0` → `Some(0)`、`anything_7` → `Some(7)`。
///
/// **不宽容** —— 这正是原版的行为，也是 `docs/10` 附录 A 那个实测的解释：
/// `parse::<u32>()` 不跳过空白，所以 `"level_20\n"` 的最后一段是 `"20\n"`，
/// 解析**失败** ⇒ 进度读成 0。写文件时多一个换行，玩家的进度就归零。
```

### `L2079–L2082` — fn decode_save(content: Option<&str>) -> u32

```rust
/// 读存档（`0x418170` 的等价实现）。
///
/// `content` 为 `None` 表示文件打不开（不存在 / 打不开）。原版这种情况下返回 `(0, 0)`，
/// 这里同样返回 `0`。解析失败也返回 `0` —— **这是原版的选择**，不是"容错"。
```

### `L2087–L2091` — fn encode_save(level: u32) -> String

```rust
/// 生成存档内容（`0x4183b0` 交给 `store_string` 的那个字符串）。
///
/// **没有尾换行**。`FileAccess::store_string` 只写字符串本身、不加换行
/// （`0x3ea720` 的字节里没有 `store_line`，见 `docs/10` §2），
/// 所以这个串的长度必须恰好是 `7`（`level_0`）或 `8`（`level_20`）。
```

### `L2096–L2112` — enum SaveAction

```rust
/// 写不写？`0x4183b0` 的那段判定，逐条照搬。
///
/// 反汇编（`0x418554`…`0x4185b7`）：
///
/// ```text
/// ok_new, new = parse(要写的串)          // 0x418554 → ebx = ok1, ebp = new
/// ok_old, old = parse(文件现有内容)      // 0x418563 → ecx/eax = ok2, edx = old
/// 0x418570  or (!ok1), (!ok2); je 0x4185b3   // 两个都成功 → 去比较
/// 0x418574  cmp ok2, 1; jne 0x4185b7         // 旧值无效 → 写
/// 0x418579                                    // 旧值有效但新串无效 → 不写
/// 0x4185b3  cmp new, old; jbe 0x418579        // new <= old → 不写
/// 0x4185b7                                    // 写
/// ```
///
/// 两处容易写错的语义：
/// 1. 旧值**解析不出来**（文件不存在、空、或带了换行）⇒ **写**；
/// 2. 新串**解析不出来**但旧值好着 ⇒ **不写**（原版不会用一条坏串覆盖好存档）。
```

### `L2119` — fn save_action(existing: Option<&str>, new_text: &str) -> SaveAction

```rust
/// 见 [`SaveAction`]。
```

### `L2125` — `fn save_action(existing: Option<&str>, new_text: &str) -> SaveAction`

```rust
// 新串无效但旧值有效 ⇒ 不写；旧值无效（不论新串如何）⇒ 写
```

### `L2136–L2138` — fn save_level(existing: Option<&str>, level: u32) -> Option<String>

```rust
/// [`save_level`] 的一次调用等价物：该写就返回要落盘的字符串，否则 `None`。
///
/// `existing` 是 `campaign.save` 的当前内容（`None` = 文件不存在）。
```

### `L2147–L2154` — fn refresh_index(new_level: u32) -> u32

```rust
/// 写完之后传给刷新函数的下标：`0x4186c8` 重新解析刚写的串、`inc edx`、再
/// `call 0x418820(self, n+1)`（`0x4186d9`）。
///
/// ⇒ 刷新函数收到的是**新值 + 1**，不是新值。`0x418820` 内部有 `cmp ebp, 0x14`（=20）
/// 的钳位，所以 20 之后再 +1 会被夹住。
///
/// ⚠️ `0x418820` 到底把按钮改成什么属性（`disabled`? 换图?）**未证** ——
/// `docs/10` §5 把它判为**推断**。本函数只还原"传什么数"。
```

### `L2159–L2164` — fn is_unlocked(saved: u32, level: usize) -> bool

```rust
/// 解锁判定。
///
/// **推断**：存档里的 `level_<n>` 表示"已解锁到第 n 关"（0 基），据此 `n` 及其之前的关卡
/// 可选、`> n` 的不可选。依据是三条观测："文件里只有这一个数"、"写入单调"、
/// "写完用 `n+1` 去刷新按钮"；**缺**的是 `0x418820` 里那几个节点访问器究竟落到哪个属性
/// （`docs/10` §5）。
```

### `L2241–L2242` — `mod tests > fn original_layout_callbacks_and_probe_sequences()`

```rust
// tools/owner_queries.py observes one opposing lookup per
// human in each versus sample, even for an empty path table.
```

### `L2262–L2263` — fn original_layouts_before_and_after_terrain_retries()
- Scope: `mod tests`

```rust
/// Replay every complete candidate at 0x46716a. This also covers terrain
/// discarded at the next clear_buffer, absent from the eventual wire.
```

### `L2350` — `mod tests > fn functions_table_is_exactly_the_forty_anchors()`

```rust
// 40 个、地址严格递增、四类都非空 —— 防的是"抄错一行"。
```

### `L2363–L2367` — `mod tests > fn functions_table_is_exactly_the_forty_anchors()`

```rust
// 40 = 1 分派 + 13 开场臂 + 6 预设闭包 + 20 第二闭包。
// 缺口是**有锚才登记**造成的，不是漏：
//   * 散布式的 4 个预设形参（0x49fe80/0x4a12f0/0x4a2410/0x4a2da0）没有 Location 锚
//     ⇒ 只有第 0/1/2/3/12/16 关的预设闭包出现在这 40 个里；
//   * 第 3 关的第二闭包 0x49f360 也没有锚。
```

### `L2373` — `mod tests > fn functions_table_is_exactly_the_forty_anchors()`

```rust
// 预设闭包恰好是"无障碍 3 + 中心单障碍 3"
```

### `L2381` — `mod tests > fn functions_table_is_exactly_the_forty_anchors()`

```rust
// 第二闭包除第 3 关外每关一个
```

### `L2390` — `mod tests > fn functions_table_is_exactly_the_forty_anchors()`

```rust
// 每个登记项的 level 都与 SETUPS 里对应的地址一致（防"关号抄错"）
```

### `L2405` — fn start_arms_are_either_standalone_or_inlined_in_the_dispatch()
- Scope: `mod tests`

```rust
/// 每个 `start_fn` 要么就是某个独立函数的入口，要么落在分派函数体内（内联的 8 关）。
```

### `L2409` — inline: `let dispatch_end = 0x49e570u32;`

```rust
// 分派函数之后的第一个函数入口
```

### `L2417` — `mod tests > fn start_arms_are_either_standalone_or_inlined_in_the_dispatch()`

```rust
// 独立臂恰好 13 个（21 - 内联的 8 个）
```

### `L2443` — fn trailing_newline_makes_the_progress_zero()
- Scope: `mod tests`

```rust
/// `docs/10` 附录 A 的用户实测：`echo 'level_20' > campaign.save`（9 字节）后进度归零。
```

### `L2451` — `mod tests > fn trailing_newline_makes_the_progress_zero()`

```rust
// 对照：干净的行才解析得出
```

### `L2474` — `mod tests > fn write_is_monotonic()`

```rust
// 只增不减
```

### `L2478` — `mod tests > fn write_is_monotonic()`

```rust
// 文件不存在 / 解析不出来 ⇒ 写
```

### `L2482` — `mod tests > fn write_is_monotonic()`

```rust
// 新串坏、旧值好 ⇒ 不写（不用坏串覆盖好存档）
```

### `L2484` — `mod tests > fn write_is_monotonic()`

```rust
// save_level 是同一判定的封装
```

### `L2506–L2508`

```rust
// ---------------------------------------------------------------------------
// 6. 关卡预览表。双端构造和查询见 tools/level_manager_oracle.py。
// ---------------------------------------------------------------------------
```

### `L2510` — const LEVEL_DATA_SIZE: usize = 0x40

```rust
/// 〔观测〕槽步长 0x58，两个原版查询函数都返回槽首 +0x18。剩余 0x40 为值。
```

### `L2513–L2514` — struct LevelData

```rust
/// 〔观测〕两个字符串分别在 +0x00、+0x18，可选上限在 +0x30，模式字在 +0x38。
/// 〔推断〕用拥有缓冲区的 String 表达三字的容量、指针和长度。
```

### `L2525–L2526` — fn new() -> Self
- Scope: `impl GraphwarLevelManager`

```rust
/// 〔观测〕Linux 0x4ad380 / Android 0x404760 一次返回含 21 个键的 48 字节表。
/// 复用静态常量，预览回合数从弹窗字段取，不能直接使用对局上限。
```

### `L2543–L2544` — fn get_level_data(&self, key: &str) -> Option<&LevelData>
- Scope: `impl GraphwarLevelManager`

```rust
/// 〔观测〕Linux 0x4a51c0 / Android 0x3fc6d4 复制查询键，按长度和内容查表。
/// 命中返回表内的值地址，未命中返回空指针。
```
