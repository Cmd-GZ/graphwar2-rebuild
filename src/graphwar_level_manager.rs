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

use std::cell::RefCell;
use std::rc::Rc;

use crate::_scaffold::rng::ChaCha12;
use crate::graphwar_color_manager::GraphwarColorManager;
use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_state_manager::GraphwarGameStateManager;
use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
use crate::graphwar_level_generator::{self, GraphwarLevelGenerator, Obstacle};
use crate::graphwar_mode_manager::{GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_path_calculator::GraphwarPathCalculator;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_turn_manager::TurnManager;

// ---------------------------------------------------------------------------
// 1. 40 个函数的角色分类
// ---------------------------------------------------------------------------

/// 一个可归属函数在本模块里扮演的角色。
///
/// 四个变体的判据都是**调用形态**（谁调它、它的实参里放了什么），不是函数名猜测。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role {
    /// 关卡命令分派：`level_<n>` 字符串 → 该关开场臂（`0x499740`，8 关分支体内联在这里）。
    Dispatch,
    /// 一关的开场臂：调 `0x466d20` 并设置模式/队伍/回合。
    StartArm,
    /// 障碍生成预设闭包（`FnMut`），作为 `0x466d20` 的第 3 个实参（`rdx`）。
    ObstaclePreset,
    /// 同一次调用的另一个闭包（第 5 个实参 `r8`）：**返回 bool 的谓词**（观测）。
    /// 根据本关约束接受布局或让生成器重新布阵，见模块文档。
    SecondClosure,
}

/// 一个可归属函数的登记项。`addr` 是 ELF 虚地址（Ghidra/REA 地址 = 它 + `0x100000`）。
#[derive(Debug, Clone, Copy)]
pub struct FunctionEntry {
    pub addr: u32,
    pub role: Role,
    /// 该函数服务的关卡下标（0 基）。分派函数为 `None`。
    pub level: Option<u8>,
}

/// 本模块的 40 个可归属函数（`fixtures/module_funcs.tsv` 的观测层，地址已逐个核对）。
///
/// 顺序 = 模块内的地址顺序，便于与 `objdump -d` 对照。
pub const FUNCTIONS: [FunctionEntry; 40] = [
    // 1 个分派函数；21 关里 0/1/2/3/10/11/12/13 这 8 关的分支体内联在它里面。
    FunctionEntry { addr: 0x499740, role: Role::Dispatch, level: None },
    FunctionEntry { addr: 0x49e570, role: Role::ObstaclePreset, level: Some(0) },
    FunctionEntry { addr: 0x49e650, role: Role::SecondClosure, level: Some(0) },
    FunctionEntry { addr: 0x49e880, role: Role::SecondClosure, level: Some(1) },
    FunctionEntry { addr: 0x49eab0, role: Role::ObstaclePreset, level: Some(1) },
    FunctionEntry { addr: 0x49eb90, role: Role::SecondClosure, level: Some(2) },
    FunctionEntry { addr: 0x49f1c0, role: Role::ObstaclePreset, level: Some(2) },
    FunctionEntry { addr: 0x49f370, role: Role::ObstaclePreset, level: Some(3) },
    FunctionEntry { addr: 0x49f510, role: Role::StartArm, level: Some(4) },
    FunctionEntry { addr: 0x49fea0, role: Role::SecondClosure, level: Some(4) },
    FunctionEntry { addr: 0x4a04d0, role: Role::StartArm, level: Some(5) },
    FunctionEntry { addr: 0x4a0db0, role: Role::SecondClosure, level: Some(5) },
    FunctionEntry { addr: 0x4a1310, role: Role::StartArm, level: Some(6) },
    FunctionEntry { addr: 0x4a1cd0, role: Role::SecondClosure, level: Some(6) },
    FunctionEntry { addr: 0x4a2430, role: Role::StartArm, level: Some(7) },
    FunctionEntry { addr: 0x4a2dc0, role: Role::SecondClosure, level: Some(7) },
    FunctionEntry { addr: 0x4a33f0, role: Role::StartArm, level: Some(8) },
    FunctionEntry { addr: 0x4a3df0, role: Role::SecondClosure, level: Some(8) },
    FunctionEntry { addr: 0x4a43a0, role: Role::StartArm, level: Some(9) },
    FunctionEntry { addr: 0x4a4c80, role: Role::SecondClosure, level: Some(9) },
    FunctionEntry { addr: 0x4a5390, role: Role::SecondClosure, level: Some(10) },
    FunctionEntry { addr: 0x4a5940, role: Role::SecondClosure, level: Some(11) },
    FunctionEntry { addr: 0x4a5e80, role: Role::ObstaclePreset, level: Some(12) },
    FunctionEntry { addr: 0x4a6020, role: Role::SecondClosure, level: Some(12) },
    FunctionEntry { addr: 0x4a63d0, role: Role::SecondClosure, level: Some(13) },
    FunctionEntry { addr: 0x4a6980, role: Role::StartArm, level: Some(14) },
    FunctionEntry { addr: 0x4a73b0, role: Role::SecondClosure, level: Some(14) },
    FunctionEntry { addr: 0x4a78f0, role: Role::StartArm, level: Some(15) },
    FunctionEntry { addr: 0x4a8320, role: Role::SecondClosure, level: Some(15) },
    FunctionEntry { addr: 0x4a8860, role: Role::StartArm, level: Some(16) },
    FunctionEntry { addr: 0x4a91b0, role: Role::SecondClosure, level: Some(16) },
    FunctionEntry { addr: 0x4a93e0, role: Role::ObstaclePreset, level: Some(16) },
    FunctionEntry { addr: 0x4a94c0, role: Role::StartArm, level: Some(17) },
    FunctionEntry { addr: 0x4a9f00, role: Role::SecondClosure, level: Some(17) },
    FunctionEntry { addr: 0x4aa640, role: Role::StartArm, level: Some(18) },
    FunctionEntry { addr: 0x4aafc0, role: Role::SecondClosure, level: Some(18) },
    FunctionEntry { addr: 0x4ab500, role: Role::StartArm, level: Some(19) },
    FunctionEntry { addr: 0x4abf00, role: Role::SecondClosure, level: Some(19) },
    FunctionEntry { addr: 0x4ac440, role: Role::StartArm, level: Some(20) },
    FunctionEntry { addr: 0x4ace40, role: Role::SecondClosure, level: Some(20) },
];

/// 关卡数：构造函数的 21 次插入（另有两处独立证据，见 `docs/10` §5）。
pub const LEVEL_COUNT: usize = 21;

/// 最后一个关卡下标（0 基）＝ 20。`0x418820` 里 `cmp ebp, 0x14` 的立即数。
pub const MAX_LEVEL_INDEX: u32 = 20;

// ---------------------------------------------------------------------------
// 2. 每关的 4 个模式字节（`+0x38..+0x3b`）
// ---------------------------------------------------------------------------

// 三个模式枚举**不再在本模块重复定义**（T66 收敛，`docs/06-verification.md` (6-117)）：
// 原版每个模式枚举只有**一个** serde 实现（T56 `docs/06-verification.md` (6-109.4) 逐位），
// 规范位置是 `graphwar_mode_manager`（`AxisMode`/`FunctionMode`）与 `graphwar_turn_manager`（`TurnMode`）。
// 这里保留 `pub use`，本模块的 `LevelModes` 与 21 关 `SETUPS` 表继续用同名类型（调用方零改动）。
pub use crate::graphwar_mode_manager::{AxisMode, FunctionMode};
pub use crate::graphwar_turn_manager::TurnMode;

/// 一关的 4 个模式字节。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LevelModes {
    pub function: FunctionMode,
    pub turns: TurnMode,
    pub axis: AxisMode,
    /// `+0x3b`。21/21 恒为 `5`。
    ///
    /// **逐位**（2026-11-07 升档）：判为"时间档 5 = `TimerInf`"。
    /// 直接证据：`graphwar_setup_control` 的时间档名字表第 11 项就是字面量 `"TimerInf"`
    /// （`docs/10 §7` 第 6 条 + `docs/16 §16.1` 的逐字节复核），而判别值 5 与它同表对齐。
    /// 旁证：运行时 `TimeModeInfo` 21/21 都是 `TimerInf`（同向）。
    pub time_byte: u8,
}

/// `+0x3b` 在 21 关里的取值（`mov dword ptr [rsp + 0x58], 0x0503_0000` 的最高字节）。
pub const TIME_BYTE_ALL_LEVELS: u8 = 0x05;

// ---------------------------------------------------------------------------
// 3. 21 关的 UI 记录（`GraphwarLevelManager::new`，`0x4ad380`）
// ---------------------------------------------------------------------------

/// 供下标访问的静态记录。
///
/// 弹窗记录另含 `+0x30..+0x38` 的回合上限，见 CampaignLevel::popup_turn_limit。
/// `level_10` 的弹窗给 4，实战给 6。此处仅列静态标题、描述与模式。

#[derive(Debug, Clone, Copy)]
pub struct LevelInfo {
    /// 0 基下标，同时是 `level_<index>` 与 `Level <index>` 里的数字。
    pub index: u8,
    /// 存档/命令分派用的键：`level_0` … `level_20`。
    pub key: &'static str,
    /// 界面标题：`Level 0` … `Level 20`（21/21 逐字节精确）。
    pub title: &'static str,
    /// 关卡描述原文（`.rodata`，未做任何改写；第 16 关的 `writting` 是原版自带的拼写）。
    pub description: &'static str,
    /// 该分支里 `mov qword ptr [rsp + 0x38], <len>` 的立即数。
    /// 它与 `description.len()` 相等是 21/21 的**逐位**检查（见 `tests/`）。
    pub description_len: usize,
    pub modes: LevelModes,
}

const fn modes(function: FunctionMode, turns: TurnMode, axis: AxisMode) -> LevelModes {
    LevelModes {
        function,
        turns,
        axis,
        time_byte: TIME_BYTE_ALL_LEVELS,
    }
}

/// 21 关的 UI 记录，按关卡下标排列。
///
/// 键与标题的构造点逐关可查（`docs/10` §2 的表；两种编码：0–9 两条 `mov dword`，
/// 10–20 一条 `movabs`）。描述串在 `.rodata` 的首地址：`0x1c21b1`、`0x1c21d9`、…、`0x1c277a`
/// （第 9 关例外，在 `0x1bcaa0`）。
pub const LEVELS: [LevelInfo; LEVEL_COUNT] = [
    LevelInfo {
        index: 0,
        key: "level_0",
        title: "Level 0",
        description: "Write a function of x to hit the target.",
        description_len: 40,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 1,
        key: "level_1",
        title: "Level 1",
        description: "A constant is always added to your function. You can see it on the bottom right corner of the screen. It makes sure the function is shot by your soldier.",
        description_len: 153,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 2,
        key: "level_2",
        title: "Level 2",
        description: "There are obstacles in the cartesian plane that don't let your function go through. Try to make a function that goes around them.",
        description_len: 129,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 3,
        key: "level_3",
        title: "Level 3",
        description: "You now have multiple soldiers in your team. At each turn you will shoot from a different one.",
        description_len: 94,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 4,
        key: "level_4",
        title: "Level 4",
        description: "Try going around a plane with more obstacles.",
        description_len: 45,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 5,
        key: "level_5",
        title: "Level 5",
        description: "Play against an opponent that shoots back.",
        description_len: 42,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 6,
        key: "level_6",
        title: "Level 6",
        description: "You must hit these targets in a single shot to destroy them.",
        description_len: 60,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 7,
        key: "level_7",
        title: "Level 7",
        description: "Destroy your target in your first try.",
        description_len: 38,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 8,
        key: "level_8",
        title: "Level 8",
        description: "Hit all targets in a single shot to destroy them.",
        description_len: 49,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 9,
        key: "level_9",
        title: "Level 9",
        description: "Play against a smarter opponent.",
        description_len: 32,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 10,
        key: "level_10",
        title: "Level 10",
        description: "Hit all targets in a single shot to destroy them. The finer grid lines are gone.",
        description_len: 80,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryFive),
    },
    LevelInfo {
        index: 11,
        key: "level_11",
        title: "Level 11",
        description: "Play against an opponent on a plane with fewer grid lines. You and the opponent are also firing simultaneously.",
        description_len: 111,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SimultaneousTurns, AxisMode::EveryFive),
    },
    LevelInfo {
        index: 12,
        key: "level_12",
        title: "Level 12",
        description: "Most grid lines are gone. Try hitting a target.",
        description_len: 47,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 13,
        key: "level_13",
        title: "Level 13",
        description: "Destroy two targets in a single shot.",
        description_len: 37,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 14,
        key: "level_14",
        title: "Level 14",
        description: "Play against an opponent with almost no grids.",
        description_len: 46,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SimultaneousTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 15,
        key: "level_15",
        title: "Level 15",
        description: "The main axes are gone. The opponent is smarter than ever.",
        description_len: 58,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::NoAxis),
    },
    LevelInfo {
        index: 16,
        key: "level_16",
        title: "Level 16",
        description: "You are now writting a differential equation instead of a function. Write a differential equation in terms of x and y. Your shot will be the solution to the differential equation using the position of the soldier that shot it as the initial condition.",
        description_len: 251,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 17,
        key: "level_17",
        title: "Level 17",
        description: "You must hit both targets in a single shot with a differential equation to destroy them.",
        description_len: 88,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 18,
        key: "level_18",
        title: "Level 18",
        description: "Fight an opponent with differential equations.",
        description_len: 46,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 19,
        key: "level_19",
        title: "Level 19",
        description: "Fight an opponent with differential equations with less grid lines.",
        description_len: 67,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 20,
        key: "level_20",
        title: "Level 20",
        description: "Fight an opponent with differential equations and no grid lines.",
        description_len: 64,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::NoAxis),
    },
];

/// `level_info()` 的下标访问。越界返回 `None`。
pub fn level_info(index: usize) -> Option<&'static LevelInfo> {
    LEVELS.get(index)
}

/// 用键（`level_<n>`）反查关卡。原版是字符串 `match`（`0x499740` 里的 7/8 字节比较）。
///
/// ⚠️ 这里**按整串相等**比较：`level_2\n` 不会命中。原版也是逐字节比对，
/// 但它的"7 字节键 / 8 字节键"两条比较链的**完整**等价性我只按 `docs/10` §6 的表核过，
/// 没有把 21 条比较指令逐条映到本函数（标 **观测**）。
pub fn level_by_key(key: &str) -> Option<&'static LevelInfo> {
    LEVELS.iter().find(|l| l.key == key)
}

// ---------------------------------------------------------------------------
// 4. 21 关的开局参数（开场臂 + 闭包表）
// ---------------------------------------------------------------------------

/// 障碍生成预设。三类本体在二进制里是**不同的函数**（`docs/11` §1/§4.5）。
///
/// * [`ObstaclePreset::None`] —— `0x49e570` / `0x49eab0` / `0x4a93e0`：只调
///   `reset_mask`（`0x3f19a0`），**不**放障碍；
/// * [`ObstaclePreset::CentreSingle`] —— `0x49f1c0` / `0x49f370` / `0x4a5e80`：
///   `reset_mask` → `u = (next_u64 >> 11)·2^-53` → `place_obstacle(原点, u*5.0 + 3.0)`；
/// * [`ObstaclePreset::Scatter`] —— 四个复用的闭包，递增弱引用，设置 `esi = min_count` 后尾跳到 `0x466c40`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ObstaclePreset {
    /// 无障碍（掩膜仍然会被重置）。
    None,
    /// 中心单障碍：位置恒 `(0.0, 0.0)`，半径 `u*5.0 + 3.0 ∈ [3, 8)`。
    CentreSingle,
    /// 随机散布：个数 `trunc(N(0,1)*7 + 15)`，被 `min_count` 抬高（下界，不是定值）。
    Scatter { min_count: i32 },
}

/// 一关的开局参数。
#[derive(Debug, Clone, Copy)]
pub struct LevelSetup {
    /// 该关开场臂的入口（`level_<n>` 分派跳到的地方）。8 关的臂内联在 `0x499740` 里，
    /// 那些下标给的是**臂的起始地址**（不是函数入口，因为它们不是独立函数）。
    pub start_fn: u32,
    /// 障碍预设闭包（`FnMut`）的入口地址。散布式闭包尾调用 `0x466c40`。
    pub preset_fn: u32,
    pub preset: ObstaclePreset,
    /// 布局验收闭包的入口。几何条件和路径表查询见 CampaignLayout。
    ///
    /// 第 3 关的 `0x49f360` 是 `mov al, 1; ret`，3 B FDE，捕获为空。
    pub second_fn: u32,
    /// `0x476320(mgr, player, N)` 的 `edx` 立即数 = 该关我方士兵数。
    pub soldiers: u32,
    /// `0x46f310(team)` 的调用次数 = 该关目标数。
    pub targets: u32,
    /// `bot_added_event` 载荷第 3 个 u32 = Bot 难度值；`None` = 该关没有对手。
    ///
    /// 取值 `3/25/50/100/250` 表示代数上限，`level_11` 的 50 属于 26..=100 档。
    /// 见 `docs/13-ai.md` §1。
    pub bot: Option<u32>,
    /// `turn_limit_info` 载荷 `(1, N)` 的 `N`；`None` = 无上限。
    ///
    /// 首字是 Option 判别值。0x5041b0 解码 None / Some(0)，0x475a5e 从 GSM+200 读取。
    pub turn_limit: Option<u32>,
    /// 部分击中靶子回合末全部复原开关（C-04 三平台逐位裁决）。
    ///
    /// 仅第 6 / 8 / 10 / 13 / 17 关由对应开场臂写为 `true`，其余 16 关保留构造默认值 `false`；
    /// 详见 `fixtures/windows_campaign_target_reset.json` 与 `C04_TARGET_RESET_FLAGS`。
    pub target_reset: bool,
}

// ---------------------------------------------------------------------------
/// 〔观测〕0x46716a 调用第二个闭包。保留原表顺序，尤其是第一个靶子和最靠左
/// 的靶子可能不同。每次调用重新取位置和路径。各入口见 level_setup_anchors.tsv。
struct CampaignLayout<'a> {
    humans: &'a [u32],
    #[cfg(test)]
    bots: &'a [u32],
    targets: &'a [u32],
}

impl CampaignLayout<'_> {
    /// 路径表缺少整行时保留 None。0x4a104f 和 0x4a417c 对缺行的处理不同。
    fn reaches(
        paths: &std::collections::HashMap<u32, Vec<u32>>,
        source: u32,
        goals: &[u32],
    ) -> Option<bool> {
        paths
            .get(&source)
            .map(|row| goals.iter().all(|target| row.contains(target)))
    }

    /// 0x8870b0 规一化方向，长度为零时保留原分量。每次先走 0.05 再探测，
    /// 探测后才比较 x，所以会取到第一个越过靶子横坐标的点。上限 1000 个点。
    fn blocked(
        mut p: [f64; 2],
        target: [f64; 2],
        mut is_obstacle: impl FnMut([f64; 2]) -> bool,
        stop_on_hit: bool,
    ) -> bool {
        let dx = target[0] - p[0];
        let dy = target[1] - p[1];
        let squared = dy * dy + dx * dx;
        let step = |d: f64| {
            let component = if squared == 0.0 {
                d
            } else {
                d / squared.sqrt()
            };
            component * 0.05
        };
        let delta = [step(dx), step(dy)];
        let mut hit = false;
        for _ in 0..1000 {
            p[0] += delta[0];
            p[1] += delta[1];
            hit |= is_obstacle(p);
            if (stop_on_hit && hit) || p[0] > target[0] {
                break;
            }
        }
        hit
    }

    fn slope(&self, mut position: impl FnMut(u32) -> [f64; 2]) -> bool {
        // 0x49e7a8..0x49e7df，0x49e9d8，0x4a9308。相等和 NaN 都不通过。
        let b = position(self.targets[0]);
        let a = position(self.humans[0]);
        let slope = ((b[1] - a[1]) / (b[0] - a[0])).abs();
        0.1 < slope && slope < 2.0
    }

    fn barrier<P>(
        &self,
        rule: Barrier,
        mut position: impl FnMut(u32) -> [f64; 2],
        is_obstacle: impl FnMut([f64; 2]) -> bool,
        paths: impl FnOnce() -> P,
    ) -> bool
    where
        P: FnMut(u32, &[u32]) -> Option<bool>,
    {
        let shooter = self.humans[0];
        let b = position(self.targets[0]);
        let a = position(shooter);
        // 0x4a6253 命中就返回，不求路径。其余三关走完整段，再调用 0x467530。
        if let Barrier::HitOnly = rule {
            return Self::blocked(a, b, is_obstacle, true);
        }
        let blocked = Self::blocked(a, b, is_obstacle, false);
        let reached = paths()(shooter, &self.targets[..1]) == Some(true);
        let separated = match rule {
            Barrier::Beyond(dx) => a[0] < -dx && b[0] > dx,
            _ => true,
        };
        blocked && reached && separated
    }

    fn connected<P>(
        &self,
        leftmost: bool,
        mut position: impl FnMut(u32) -> [f64; 2],
        paths: impl FnOnce() -> P,
    ) -> bool
    where
        P: FnMut(u32, &[u32]) -> Option<bool>,
    {
        let shooter = self.humans[0];
        let x = position(shooter)[0];
        let mut reaches = paths();
        let from_shooter = reaches(shooter, self.targets) != Some(false);
        let from_target = if leftmost {
            // 0x4a201c..0x4a2024 严格比较，等横坐标时保留先遇到的那个。
            let mut first = self.targets[0];
            let mut left = position(first)[0];
            for &target in &self.targets[1..] {
                let tx = position(target)[0];
                if left > tx {
                    first = target;
                    left = tx;
                }
            }
            reaches(first, self.targets) != Some(false)
        } else {
            // 0x4a4064..0x4a417c 只查首靶的行，目标集合包含它自己。
            reaches(self.targets[0], self.targets) == Some(true)
        };
        x < -10.0 && from_shooter && from_target
    }

    fn versus(
        humans: &[u32],
        mut opponents: impl FnMut() -> Vec<u32>,
        mut reaches: impl FnMut(u32, &[u32]) -> Option<bool>,
    ) -> bool {
        // 0x4a0f5e / 0x4a125a。每个射手重查一次对手，即使路径表为空。
        // 当前行未包含目标时只退出内层循环。
        let mut ok = true;
        for &source in humans {
            for target in &opponents() {
                if reaches(source, std::slice::from_ref(target)) == Some(false) {
                    ok = false;
                    break;
                }
            }
        }
        ok
    }

    // 单独执行原版闭包的夹具只有关号与本次布局。实机分派在各开场臂里。
    #[cfg(test)]
    fn accepts<P>(
        &self,
        level: usize,
        position: impl FnMut(u32) -> [f64; 2],
        is_obstacle: impl FnMut([f64; 2]) -> bool,
        paths: impl FnOnce() -> P,
    ) -> bool
    where
        P: FnMut(u32, &[u32]) -> Option<bool>,
    {
        match level {
            0 | 1 | 16 => self.slope(position),
            2 => self.barrier(Barrier::Reachable, position, is_obstacle, paths),
            3 => true,
            4 => self.barrier(Barrier::Beyond(15.0), position, is_obstacle, paths),
            7 => self.barrier(Barrier::Beyond(10.0), position, is_obstacle, paths),
            12 => self.barrier(Barrier::HitOnly, position, is_obstacle, paths),
            6 | 17 => self.connected(true, position, paths),
            8 | 10 | 13 => self.connected(false, position, paths),
            5 | 9 | 11 | 14 | 15 | 18 | 19 | 20 => Self::versus(self.humans, || self.bots.to_vec(), paths()),
            _ => unreachable!("invalid campaign index"),
        }
    }
}

enum Barrier {
    HitOnly,
    Reachable,
    Beyond(f64),
}

type Modules = Rc<RefCell<GraphwarModuleContainer>>;

fn obstacles(modules: &Modules) -> Rc<RefCell<GraphwarObstacleManager>> {
    modules.borrow().get_module().expect("campaign obstacles")
}

fn center_obstacle(modules: &Modules, next: &mut dyn FnMut() -> u64) {
    let handle = obstacles(modules);
    let obstacles = handle.borrow();
    obstacles.clear_obstacles();
    obstacles.add_obstacle([0.0, 0.0], graphwar_level_generator::center_radius(next));
}

fn path_lookup(modules: &Modules) -> impl Fn(u32, &[u32]) -> Option<bool> {
    let paths = GraphwarPathCalculator::calculate_paths(&Rc::downgrade(modules));
    move |id, goals| CampaignLayout::reaches(&paths, id, goals)
}

// 以下数据只在一次验收内有效。每次重排后重新取表，尤其不能缓存上一轮的路径。
struct TargetAttempt<'a> {
    shooter: u32,
    targets: Vec<u32>,
    positions: &'a RefCell<GraphwarPlanePosManager>,
}

impl<'a> TargetAttempt<'a> {
    fn read(
        targets: &RefCell<GraphwarTargetManager>,
        soldiers: &RefCell<SoldierTable>,
        positions: &'a RefCell<GraphwarPlanePosManager>,
    ) -> Self {
        Self {
            targets: targets.borrow().get_all_targets().copied().collect(),
            shooter: soldiers.borrow().get_all_soldiers().copied().next().expect("campaign soldier"),
            positions,
        }
    }

    fn layout(&self) -> CampaignLayout<'_> {
        CampaignLayout {
            humans: std::slice::from_ref(&self.shooter),
            #[cfg(test)]
            bots: &[],
            targets: &self.targets,
        }
    }

    fn position(&self, id: u32) -> [f64; 2] {
        let p = self.positions.borrow().get_position(id).expect("placed entity");
        [p.pos_x, p.pos_y]
    }

    fn slope(&self) -> bool {
        self.layout().slope(|id| self.position(id))
    }

    fn barrier(&self, modules: &Modules, rule: Barrier) -> bool {
        let obstacles = obstacles(modules);
        self.layout().barrier(
            rule,
            |id| self.position(id),
            |p| obstacles.borrow().is_obstacle(p),
            || path_lookup(modules),
        )
    }

    fn connected(&self, modules: &Modules, leftmost: bool) -> bool {
        self.layout().connected(leftmost, |id| self.position(id), || path_lookup(modules))
    }
}

fn versus(
    soldiers: &RefCell<SoldierTable>,
    modules: &Modules,
    human: u32,
    bot: u32,
) -> bool {
    // 0x4a0de5 开始共享借用，0x4a0e1a 先计算路径，0x4a0e72 再查己方。
    let soldiers = soldiers.borrow();
    let paths = path_lookup(modules);
    let humans = soldiers.get_soldiers_from_owner(human);
    CampaignLayout::versus(&humans, || soldiers.get_soldiers_from_owner(bot), paths)
}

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

/// 0x452400..0x452419 传给 0x499740 的借用。随机流在原版走线程局部状态，
/// 复原侧显式传入，便于与选色、地形、布阵、回合洗牌共用相同的游标。
struct CampaignSetup<'a> {
    connection_id: u32,
    modules: &'a Rc<RefCell<GraphwarModuleContainer>>,
    queue: &'a Rc<RefCell<GraphwarEventQueue>>,
    handler: &'a mut GraphwarEventHandler,
    rng: &'a mut ChaCha12,
}

impl CampaignSetup<'_> {
    fn module<M: 'static>(&self) -> Rc<RefCell<M>> {
        self.modules
            .borrow()
            .get_module()
            .expect("campaign manager")
    }

    /// 0x499afe..0x499b19 从请求连接名下取第一个玩家。每一阶段都在
    /// 0x3d3630 清空队列，减员的 EntityRemoved 要在布局前完成。
    fn prepare_player(&mut self, index: usize) -> Option<u32> {
        let player = *self
            .module::<GraphwarPlayerManager>()
            .borrow()
            .get_players_from_connection(self.connection_id)
            .first()?;
        let gsm = self.module::<GraphwarGameStateManager>();
        gsm.borrow_mut().set_name(LEVELS[index].title);
        self.handler.process_events();
        self.module::<GraphwarTeamManager>()
            .borrow_mut()
            .add_to_team(player, GraphwarTeam::Team1);
        self.handler.process_events();
        gsm.borrow_mut()
            .set_player_num_soldiers(player, SETUPS[index].soldiers);
        self.handler.process_events();
        Some(player)
    }

    fn add_targets(&mut self, count: u32) {
        let gsm = self.module::<GraphwarGameStateManager>();
        let targets = self.module::<GraphwarTargetManager>();
        let teams = self.module::<GraphwarTeamManager>();
        let graphics = self.module::<GraphwarGraphicsManager>();
        let effects = self.module::<GraphwarEntityEffectManager>();
        for _ in 0..count {
            gsm.borrow_mut().add_target(
                &mut targets.borrow_mut(),
                &mut teams.borrow_mut(),
                &mut graphics.borrow_mut(),
                &mut effects.borrow_mut(),
                GraphwarTeam::Team2,
            );
        }
        self.handler.process_events();
    }

    /// 0x4a07f9 调用 request_new_player。0x4a080c、0x4a0851、0x4a08a6、
    /// 0x4a08e2 分别派发分配、指定队伍、BotAdded、配置士兵四批事件。
    fn add_bot(&mut self, config: LevelSetup) -> Option<u32> {
        let gsm = self.module::<GraphwarGameStateManager>();
        let teams = self.module::<GraphwarTeamManager>();
        let state = gsm.borrow().game_state();
        let bot = gsm
            .borrow_mut()
            .request_new_player(
                state,
                &mut self.module::<GraphwarPlayerManager>().borrow_mut(),
                &mut teams.borrow_mut(),
                &mut self.module::<GraphwarColorManager>().borrow_mut(),
                self.connection_id,
                self.rng,
            )?
            .player_id;
        self.handler.process_events();
        teams.borrow_mut().add_to_team(bot, GraphwarTeam::Team2);
        self.handler.process_events();
        self.queue.borrow_mut().add_event(GraphwarEvent::BotAdded(ge::BotAddedEvent {
            connection_id: self.connection_id,
            player_id: bot,
            level: config.bot.expect("bot level"),
        }));
        self.handler.process_events();
        gsm.borrow_mut()
            .set_player_num_soldiers(bot, config.soldiers);
        self.handler.process_events();
        Some(bot)
    }

    fn modes(&self) -> Rc<RefCell<GraphwarModeManager>> {
        self.module()
    }

    fn target_tables(&self) -> (
        Rc<RefCell<GraphwarTargetManager>>,
        Rc<RefCell<SoldierTable>>,
        Rc<RefCell<GraphwarPlanePosManager>>,
    ) {
        (self.module(), self.module(), self.module())
    }

    fn generate_and_start(
        &mut self,
        terrain: impl FnMut(&mut dyn FnMut() -> u64),
        accept: impl FnMut() -> bool,
    ) {
        let generator = GraphwarLevelGenerator {
            container: Rc::downgrade(self.modules),
            event_queue: self.queue.clone(),
        };
        generator.generate_level_custom(
            &mut || self.rng.next_u64(),
            Box::new(terrain),
            Box::new(accept),
        );
        self.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .start_game(self.rng);
    }
}

/// 关卡元数据表。Linux 0x499740 的开局分派不借用这张表。
pub struct GraphwarLevelManager {
    levels: std::collections::HashMap<String, LevelData>,
}

impl GraphwarLevelManager {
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
    pub fn setup_level(
        name: &str,
        connection_id: u32,
        modules: &Rc<RefCell<GraphwarModuleContainer>>,
        queue: &Rc<RefCell<GraphwarEventQueue>>,
        handler: &mut GraphwarEventHandler,
        rng: &mut ChaCha12,
    ) -> bool {
        let mut room = CampaignSetup {
            connection_id,
            modules,
            queue,
            handler,
            rng,
        };
        match name {
            "level_0" => Self::setup_level_0(&mut room),
            "level_1" => Self::setup_level_1(&mut room),
            "level_2" => Self::setup_level_2(&mut room),
            "level_3" => Self::setup_level_3(&mut room),
            "level_4" => Self::setup_level_4(&mut room),
            "level_5" => Self::setup_level_5(&mut room),
            "level_6" => Self::setup_level_6(&mut room),
            "level_7" => Self::setup_level_7(&mut room),
            "level_8" => Self::setup_level_8(&mut room),
            "level_9" => Self::setup_level_9(&mut room),
            "level_10" => Self::setup_level_10(&mut room),
            "level_11" => Self::setup_level_11(&mut room),
            "level_12" => Self::setup_level_12(&mut room),
            "level_13" => Self::setup_level_13(&mut room),
            "level_14" => Self::setup_level_14(&mut room),
            "level_15" => Self::setup_level_15(&mut room),
            "level_16" => Self::setup_level_16(&mut room),
            "level_17" => Self::setup_level_17(&mut room),
            "level_18" => Self::setup_level_18(&mut room),
            "level_19" => Self::setup_level_19(&mut room),
            "level_20" => Self::setup_level_20(&mut room),
            _ => None,
        }
        .is_some()
    }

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
    fn setup_level_0(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(0)?;
        room.add_targets(Self::LEVEL_0.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.generate_and_start(
            |_| obstacles(modules).borrow().clear_obstacles(),
            || TargetAttempt::read(&targets, &soldiers, &positions).slope(),
        );
        Some(())
    }

    pub const LEVEL_0: LevelSetup = LevelSetup {
        start_fn: 0x499957,
        preset_fn: 0x49e570,
        preset: ObstaclePreset::None,
        second_fn: 0x49e650,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: None,
        target_reset: false,
    };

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
    fn setup_level_1(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(1)?;
        room.add_targets(Self::LEVEL_1.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_1.turn_limit);
        room.generate_and_start(
            |_| obstacles(modules).borrow().clear_obstacles(),
            || TargetAttempt::read(&targets, &soldiers, &positions).slope(),
        );
        Some(())
    }

    pub const LEVEL_1: LevelSetup = LevelSetup {
        start_fn: 0x49a3f2,
        preset_fn: 0x49eab0,
        preset: ObstaclePreset::None,
        second_fn: 0x49e880,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        target_reset: false,
    };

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
    fn setup_level_2(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(2)?;
        room.add_targets(Self::LEVEL_2.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_2.turn_limit);
        room.generate_and_start(
            |next| center_obstacle(modules, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::Reachable)
            },
        );
        Some(())
    }

    pub const LEVEL_2: LevelSetup = LevelSetup {
        start_fn: 0x49af3c,
        preset_fn: 0x49f1c0,
        preset: ObstaclePreset::CentreSingle,
        second_fn: 0x49eb90,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        target_reset: false,
    };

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
    fn setup_level_3(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        room.prepare_player(3)?;
        room.add_targets(Self::LEVEL_3.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_3.turn_limit);
        room.generate_and_start(
            |next| center_obstacle(modules, next),
            || true,
        );
        Some(())
    }

    pub const LEVEL_3: LevelSetup = LevelSetup {
        start_fn: 0x49bb63,
        preset_fn: 0x49f370,
        preset: ObstaclePreset::CentreSingle,
        second_fn: 0x49f360,
        soldiers: 2,
        targets: 3,
        bot: None,
        turn_limit: Some(10),
        target_reset: false,
    };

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
    fn setup_level_4(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(4)?;
        room.add_targets(Self::LEVEL_4.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_4.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 15, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::Beyond(15.0))
            },
        );
        Some(())
    }

    pub const LEVEL_4: LevelSetup = LevelSetup {
        start_fn: 0x49f510,
        preset_fn: 0x49fe80,
        preset: ObstaclePreset::Scatter { min_count: 15 },
        second_fn: 0x49fea0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(10),
        target_reset: false,
    };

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
    fn setup_level_5(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(5)?;
        let bot = room.add_bot(Self::LEVEL_5)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_5: LevelSetup = LevelSetup {
        start_fn: 0x4a04d0,
        preset_fn: 0x4a12f0,
        preset: ObstaclePreset::Scatter { min_count: 5 },
        second_fn: 0x4a0db0,
        soldiers: 2,
        targets: 0,
        bot: Some(3),
        turn_limit: None,
        target_reset: false,
    };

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
    fn setup_level_6(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(6)?;
        room.add_targets(Self::LEVEL_6.targets);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_6.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || TargetAttempt::read(&targets, &soldiers, &positions).connected(modules, true),
        );
        Some(())
    }

    pub const LEVEL_6: LevelSetup = LevelSetup {
        start_fn: 0x4a1310,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a1cd0,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        target_reset: true,
    };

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
    fn setup_level_7(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(7)?;
        room.add_targets(Self::LEVEL_7.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_7.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 6, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::Beyond(10.0))
            },
        );
        Some(())
    }

    pub const LEVEL_7: LevelSetup = LevelSetup {
        start_fn: 0x4a2430,
        preset_fn: 0x4a2da0,
        preset: ObstaclePreset::Scatter { min_count: 6 },
        second_fn: 0x4a2dc0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(1),
        target_reset: false,
    };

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
    fn setup_level_8(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(8)?;
        room.add_targets(Self::LEVEL_8.targets);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_8.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || TargetAttempt::read(&targets, &soldiers, &positions).connected(modules, false),
        );
        Some(())
    }

    pub const LEVEL_8: LevelSetup = LevelSetup {
        start_fn: 0x4a33f0,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a3df0,
        soldiers: 1,
        targets: 3,
        bot: None,
        turn_limit: Some(6),
        target_reset: true,
    };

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
    fn setup_level_9(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(9)?;
        let bot = room.add_bot(Self::LEVEL_9)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_9: LevelSetup = LevelSetup {
        start_fn: 0x4a43a0,
        preset_fn: 0x4a12f0,
        preset: ObstaclePreset::Scatter { min_count: 5 },
        second_fn: 0x4a4c80,
        soldiers: 3,
        targets: 0,
        bot: Some(25),
        turn_limit: None,
        target_reset: false,
    };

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
    fn setup_level_10(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(10)?;
        room.add_targets(Self::LEVEL_10.targets);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[10].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_10.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || TargetAttempt::read(&targets, &soldiers, &positions).connected(modules, false),
        );
        Some(())
    }

    pub const LEVEL_10: LevelSetup = LevelSetup {
        start_fn: 0x499e1e,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a5390,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        target_reset: true,
    };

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
    fn setup_level_11(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(11)?;
        let bot = room.add_bot(Self::LEVEL_11)?;
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[11].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<TurnManager>()
            .borrow_mut()
            .set_turn_mode(LEVELS[11].modes.turns);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_11: LevelSetup = LevelSetup {
        start_fn: 0x49a924,
        preset_fn: 0x4a12f0,
        preset: ObstaclePreset::Scatter { min_count: 5 },
        second_fn: 0x4a5940,
        soldiers: 3,
        targets: 0,
        bot: Some(50),
        turn_limit: None,
        target_reset: false,
    };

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
    fn setup_level_12(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(12)?;
        room.add_targets(Self::LEVEL_12.targets);
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[12].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_12.turn_limit);
        room.generate_and_start(
            |next| center_obstacle(modules, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::HitOnly)
            },
        );
        Some(())
    }

    pub const LEVEL_12: LevelSetup = LevelSetup {
        start_fn: 0x49b472,
        preset_fn: 0x4a5e80,
        preset: ObstaclePreset::CentreSingle,
        second_fn: 0x4a6020,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        target_reset: false,
    };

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
    fn setup_level_13(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(13)?;
        room.add_targets(Self::LEVEL_13.targets);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[13].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_13.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || TargetAttempt::read(&targets, &soldiers, &positions).connected(modules, false),
        );
        Some(())
    }

    pub const LEVEL_13: LevelSetup = LevelSetup {
        start_fn: 0x49bf41,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a63d0,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(5),
        target_reset: true,
    };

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
    fn setup_level_14(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(14)?;
        let bot = room.add_bot(Self::LEVEL_14)?;
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[14].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<TurnManager>()
            .borrow_mut()
            .set_turn_mode(LEVELS[14].modes.turns);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_14: LevelSetup = LevelSetup {
        start_fn: 0x4a6980,
        preset_fn: 0x4a12f0,
        preset: ObstaclePreset::Scatter { min_count: 5 },
        second_fn: 0x4a73b0,
        soldiers: 4,
        targets: 0,
        bot: Some(100),
        turn_limit: None,
        target_reset: false,
    };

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
    fn setup_level_15(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(15)?;
        let bot = room.add_bot(Self::LEVEL_15)?;
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[15].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<TurnManager>()
            .borrow_mut()
            .set_turn_mode(LEVELS[15].modes.turns);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_15: LevelSetup = LevelSetup {
        start_fn: 0x4a78f0,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a8320,
        soldiers: 5,
        targets: 0,
        bot: Some(250),
        turn_limit: None,
        target_reset: false,
    };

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
    fn setup_level_16(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(16)?;
        room.add_targets(Self::LEVEL_16.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes()
            .borrow_mut()
            .set_function_mode(LEVELS[16].modes.function);
        room.generate_and_start(
            |_| obstacles(modules).borrow().clear_obstacles(),
            || TargetAttempt::read(&targets, &soldiers, &positions).slope(),
        );
        Some(())
    }

    pub const LEVEL_16: LevelSetup = LevelSetup {
        start_fn: 0x4a8860,
        preset_fn: 0x4a93e0,
        preset: ObstaclePreset::None,
        second_fn: 0x4a91b0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: None,
        target_reset: false,
    };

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
    fn setup_level_17(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(17)?;
        room.add_targets(Self::LEVEL_17.targets);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes()
            .borrow_mut()
            .set_function_mode(LEVELS[17].modes.function);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_17.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || TargetAttempt::read(&targets, &soldiers, &positions).connected(modules, true),
        );
        Some(())
    }

    pub const LEVEL_17: LevelSetup = LevelSetup {
        start_fn: 0x4a94c0,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a9f00,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        target_reset: true,
    };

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
    fn setup_level_18(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(18)?;
        let bot = room.add_bot(Self::LEVEL_18)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes()
            .borrow_mut()
            .set_function_mode(LEVELS[18].modes.function);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_18: LevelSetup = LevelSetup {
        start_fn: 0x4aa640,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4aafc0,
        soldiers: 3,
        targets: 0,
        bot: Some(100),
        turn_limit: None,
        target_reset: false,
    };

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
    fn setup_level_19(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(19)?;
        let bot = room.add_bot(Self::LEVEL_19)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[19].modes.axis);
        room.modes()
            .borrow_mut()
            .set_function_mode(LEVELS[19].modes.function);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_19: LevelSetup = LevelSetup {
        start_fn: 0x4ab500,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4abf00,
        soldiers: 4,
        targets: 0,
        bot: Some(100),
        turn_limit: None,
        target_reset: false,
    };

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
    fn setup_level_20(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(20)?;
        let bot = room.add_bot(Self::LEVEL_20)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[20].modes.axis);
        room.modes()
            .borrow_mut()
            .set_function_mode(LEVELS[20].modes.function);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 15, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_20: LevelSetup = LevelSetup {
        start_fn: 0x4ac440,
        preset_fn: 0x49fe80,
        preset: ObstaclePreset::Scatter { min_count: 15 },
        second_fn: 0x4ace40,
        soldiers: 5,
        targets: 0,
        bot: Some(250),
        turn_limit: None,
        target_reset: false,
    };

    /// 按原版关卡键名（`level_0`..`level_20`）分派，返回 `(index, LevelSetup)`。
    ///
    /// 原版 `GraphwarLevelManager::setup_level` 以 `&str` 精确比对 21 个键名
    /// （7 字节与 8 字节两条分派链），非法键名直接返回无操作。
    /// 证据档：**逐位**。
    pub fn setup_level_by_name(level_name: &str) -> Option<(usize, LevelSetup)> {
        let info = level_by_key(level_name)?;
        let index = info.index as usize;
        Some((index, SETUPS[index]))
    }

    /// 获取指定关卡的完整运行时配置（合并 UI 模式四元组与开场臂参数 + C-04 复原标志）。
    ///
    /// 证据档：**逐位**（三平台 21 关逐臂核验）。
    pub fn runtime_config(index: usize) -> Option<CampaignLevelRuntimeConfig> {
        let info = level_info(index)?;
        let setup = SETUPS[index];
        let bot_soldiers = if setup.bot.is_some() { setup.soldiers } else { 0 };
        Some(CampaignLevelRuntimeConfig {
            index,
            key: info.key,
            title: info.title,
            preset: setup.preset,
            human_soldiers: setup.soldiers,
            bot_soldiers,
            targets: setup.targets,
            bot_difficulty: setup.bot,
            turn_limit: setup.turn_limit,
            target_reset: setup.target_reset,
            modes: info.modes,
        })
    }

    /// 按关卡键名（`level_0`..`level_20`）获取完整运行时配置。
    pub fn runtime_config_by_name(level_name: &str) -> Option<CampaignLevelRuntimeConfig> {
        let info = level_by_key(level_name)?;
        Self::runtime_config(info.index as usize)
    }

}

/// C-04 三平台（Linux x86-64 / Android ARM64 / Windows x86-64）逐位一致的靶子部分命中复原开关表。
///
/// 仅索引 6 / 8 / 10 / 13 / 17 为 `true`，其余 16 关保留构造默认值 `false`。
pub const C04_TARGET_RESET_FLAGS: [bool; LEVEL_COUNT] = [
    false, false, false, false, false, false, true, false, true, false, true, false, false, true,
    false, false, false, true, false, false, false,
];

/// 启用靶子部分命中复原的 5 个战役关索引（C-04 裁决集合）。
pub const C04_TARGET_RESET_LEVELS: [usize; 5] = [6, 8, 10, 13, 17];

/// 单个战役关卡的完整运行时开场配置（合并 `LEVELS` 与 `SETUPS`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CampaignLevelRuntimeConfig {
    pub index: usize,
    pub key: &'static str,
    pub title: &'static str,
    pub preset: ObstaclePreset,
    pub human_soldiers: u32,
    pub bot_soldiers: u32,
    pub targets: u32,
    pub bot_difficulty: Option<u32>,
    pub turn_limit: Option<u32>,
    pub target_reset: bool,
    pub modes: LevelModes,
}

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
pub const SETUPS: [LevelSetup; LEVEL_COUNT] = [
    GraphwarLevelManager::LEVEL_0,
    GraphwarLevelManager::LEVEL_1,
    GraphwarLevelManager::LEVEL_2,
    GraphwarLevelManager::LEVEL_3,
    GraphwarLevelManager::LEVEL_4,
    GraphwarLevelManager::LEVEL_5,
    GraphwarLevelManager::LEVEL_6,
    GraphwarLevelManager::LEVEL_7,
    GraphwarLevelManager::LEVEL_8,
    GraphwarLevelManager::LEVEL_9,
    GraphwarLevelManager::LEVEL_10,
    GraphwarLevelManager::LEVEL_11,
    GraphwarLevelManager::LEVEL_12,
    GraphwarLevelManager::LEVEL_13,
    GraphwarLevelManager::LEVEL_14,
    GraphwarLevelManager::LEVEL_15,
    GraphwarLevelManager::LEVEL_16,
    GraphwarLevelManager::LEVEL_17,
    GraphwarLevelManager::LEVEL_18,
    GraphwarLevelManager::LEVEL_19,
    GraphwarLevelManager::LEVEL_20,
];

/// 一关的静态开局参数。
pub fn level_setup(index: usize) -> Option<&'static LevelSetup> {
    SETUPS.get(index)
}

// ---------------------------------------------------------------------------
// 5. 障碍生成的分派（预设闭包的等价实现）
// ---------------------------------------------------------------------------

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
pub fn generate_obstacles(index: usize, next: &mut dyn FnMut() -> u64) -> Option<Vec<Obstacle>> {
    let setup = level_setup(index)?;
    Some(match setup.preset {
        ObstaclePreset::None => Vec::new(),
        ObstaclePreset::CentreSingle => graphwar_level_generator::generate_center(next),
        ObstaclePreset::Scatter { min_count } => graphwar_level_generator::generate(next, min_count),
    })
}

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

/// `campaign.save` 的路径常量（`.rodata 0x1bfe28`，长度 `0x14` = 20）。
pub const CAMPAIGN_SAVE_PATH: &str = "user://campaign.save";

/// 解析 `level_<n>`（`0x417ef0` 的等价实现）。
///
/// 语义：取**最后一个** `_` 之后的部分，当十进制 `u32` 解析。
/// 所以 `level_20` → `Some(20)`、`level_0` → `Some(0)`、`anything_7` → `Some(7)`。
///
/// **不宽容** —— 这正是原版的行为，也是 `docs/10` 附录 A 那个实测的解释：
/// `parse::<u32>()` 不跳过空白，所以 `"level_20\n"` 的最后一段是 `"20\n"`，
/// 解析**失败** ⇒ 进度读成 0。写文件时多一个换行，玩家的进度就归零。
pub fn parse_level_key(text: &str) -> Option<u32> {
    text.rsplit('_').next()?.parse::<u32>().ok()
}

/// 读存档（`0x418170` 的等价实现）。
///
/// `content` 为 `None` 表示文件打不开（不存在 / 打不开）。原版这种情况下返回 `(0, 0)`，
/// 这里同样返回 `0`。解析失败也返回 `0` —— **这是原版的选择**，不是"容错"。
pub fn decode_save(content: Option<&str>) -> u32 {
    content.and_then(parse_level_key).unwrap_or(0)
}

/// 生成存档内容（`0x4183b0` 交给 `store_string` 的那个字符串）。
///
/// **没有尾换行**。`FileAccess::store_string` 只写字符串本身、不加换行
/// （`0x3ea720` 的字节里没有 `store_line`，见 `docs/10` §2），
/// 所以这个串的长度必须恰好是 `7`（`level_0`）或 `8`（`level_20`）。
pub fn encode_save(level: u32) -> String {
    format!("level_{level}")
}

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
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SaveAction {
    Write,
    Skip,
}

/// 见 [`SaveAction`]。
pub fn save_action(existing: Option<&str>, new_text: &str) -> SaveAction {
    let new = parse_level_key(new_text);
    let old = existing.and_then(parse_level_key);
    let skip = match (new, old) {
        (Some(n), Some(o)) => n <= o,
        // 新串无效但旧值有效 ⇒ 不写；旧值无效（不论新串如何）⇒ 写
        (None, Some(_)) => true,
        (_, None) => false,
    };
    if skip {
        SaveAction::Skip
    } else {
        SaveAction::Write
    }
}

/// [`save_level`] 的一次调用等价物：该写就返回要落盘的字符串，否则 `None`。
///
/// `existing` 是 `campaign.save` 的当前内容（`None` = 文件不存在）。
pub fn save_level(existing: Option<&str>, level: u32) -> Option<String> {
    let text = encode_save(level);
    match save_action(existing, &text) {
        SaveAction::Write => Some(text),
        SaveAction::Skip => None,
    }
}

/// 写完之后传给刷新函数的下标：`0x4186c8` 重新解析刚写的串、`inc edx`、再
/// `call 0x418820(self, n+1)`（`0x4186d9`）。
///
/// ⇒ 刷新函数收到的是**新值 + 1**，不是新值。`0x418820` 内部有 `cmp ebp, 0x14`（=20）
/// 的钳位，所以 20 之后再 +1 会被夹住。
///
/// ⚠️ `0x418820` 到底把按钮改成什么属性（`disabled`? 换图?）**未证** ——
/// `docs/10` §5 把它判为**推断**。本函数只还原"传什么数"。
pub fn refresh_index(new_level: u32) -> u32 {
    new_level.saturating_add(1).min(MAX_LEVEL_INDEX)
}

/// 解锁判定。
///
/// **推断**：存档里的 `level_<n>` 表示"已解锁到第 n 关"（0 基），据此 `n` 及其之前的关卡
/// 可选、`> n` 的不可选。依据是三条观测："文件里只有这一个数"、"写入单调"、
/// "写完用 `n+1` 去刷新按钮"；**缺**的是 `0x418820` 里那几个节点访问器究竟落到哪个属性
/// （`docs/10` §5）。
pub fn is_unlocked(saved: u32, level: usize) -> bool {
    level as u32 <= saved
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn original_layout_callbacks_and_probe_sequences() {
        use crate::graphwar_event_handler::GraphwarEventHandler;
        use crate::graphwar_event_queue::GraphwarEventQueue;
        use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
        use serde_json::{json, Value};
        use std::cell::RefCell;
        use std::collections::HashMap;
        use std::rc::{Rc, Weak};
        let rows = include_str!("../fixtures/campaign_layout_truth.jsonl");
        let mut count = 0;
        for raw in rows.lines() {
            let row: Value = serde_json::from_str(raw).unwrap();
            let ids = |k: &str| serde_json::from_value::<Vec<u32>>(row[k].clone()).unwrap();
            let level = row["level"].as_u64().unwrap() as usize;
            let layout = CampaignLayout {
                humans: &ids("humans"),
                bots: &ids("bots"),
                targets: &ids("targets"),
            };
            for c in row["cases"].as_array().unwrap() {
                let name = format!("level_{level} {}", c["name"]);
                let coords: HashMap<u32, [f64; 2]> =
                    serde_json::from_value(c["coords"].clone()).unwrap();
                let paths: HashMap<u32, Vec<u32>> =
                    serde_json::from_value(c["paths"].clone()).unwrap();
                let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
                let mut handler = GraphwarEventHandler::new(queue.clone());
                let obstacles = GraphwarObstacleManager::new(&mut handler, queue, Weak::new());
                if let Some(circle) = c["circle"].as_array() {
                    let [x, y, r]: [f64; 3] = serde_json::from_value(json!(circle)).unwrap();
                    obstacles.borrow().add_obstacle([x, y], r);
                }
                let mut samples = 0;
                let mut hash = 0xcbf29ce484222325u64;
                let mut calls = 0;
                let mut lookups = Vec::new();
                let probe = |xy: [f64; 2]| {
                    samples += 1;
                    for b in xy.into_iter().flat_map(f64::to_le_bytes) {
                        hash = (hash ^ u64::from(b)).wrapping_mul(0x100000001b3);
                    }
                    obstacles.borrow().is_obstacle(xy)
                };
                let find = |source, goals: &[u32]| {
                    if !paths.is_empty() {
                        lookups.push(source);
                    }
                    CampaignLayout::reaches(&paths, source, goals)
                };
                let mut positions = Vec::new();
                let accept = layout.accepts(
                    level,
                    |id| {
                        positions.push(id);
                        coords[&id]
                    },
                    probe,
                    || {
                        calls += 1;
                        find
                    },
                );
                assert_eq!(json!(positions), c["positions"], "{name} positions");
                assert_eq!(json!([samples, hash]), c["samples"], "{name} probes");
                assert_eq!(json!(calls), c["calls"], "{name} path calls");
                assert_eq!(json!(lookups), c["lookups"], "{name} path lookups");
                assert_eq!(json!(accept), c["accept"], "{name} result");
                // tools/owner_queries.py observes one opposing lookup per
                // human in each versus sample, even for an empty path table.
                if matches!(level, 5 | 9 | 11 | 14 | 15 | 18 | 19 | 20) {
                    let mut queries = 0;
                    let accepted = CampaignLayout::versus(
                        layout.humans,
                        || {
                            queries += 1;
                            layout.bots.to_vec()
                        },
                        |id, goals| CampaignLayout::reaches(&paths, id, goals),
                    );
                    assert_eq!(queries, layout.humans.len(), "{name} opponent queries");
                    assert_eq!(json!(accepted), c["accept"], "{name} versus");
                }
                count += 1;
            }
        }
        assert_eq!(count, 592);
    }

    /// Replay every complete candidate at 0x46716a. This also covers terrain
    /// discarded at the next clear_buffer, absent from the eventual wire.
    #[test]
    fn original_layouts_before_and_after_terrain_retries() {
        use serde::Deserialize;
        use std::collections::HashMap;
        #[derive(Deserialize)]
        struct Opening {
            level: usize,
            roster: (Vec<u32>, Vec<u32>),
            rounds: Vec<Vec<Candidate>>,
        }
        #[derive(Deserialize)]
        struct Candidate {
            obstacles: Option<Vec<[f64; 3]>>,
            positions: Vec<(u32, f64, f64, f64)>,
            paths: Option<HashMap<u32, Vec<u32>>>,
            accept: bool,
        }
        let mut attempts = 0;
        let mut path_calls = 0;
        for line in include_str!("../fixtures/campaign_open_truth.jsonl").lines() {
            let raw: serde_json::Value = serde_json::from_str(line).unwrap();
            if raw.get("level").is_none() {
                continue;
            }
            let Opening {
                level,
                roster: (soldier_ids, targets),
                rounds,
            } = serde_json::from_value(raw).unwrap();
            let bot_player = 91 + SETUPS[level].soldiers;
            let (humans, bots): (Vec<_>, Vec<_>) =
                soldier_ids.into_iter().partition(|&id| id <= bot_player);
            let layout = CampaignLayout {
                humans: &humans,
                bots: &bots,
                targets: &targets,
            };
            let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
            let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
            let mut handler = GraphwarEventHandler::new(queue.clone());
            let positions = GraphwarPlanePosManager::with_queue(queue.clone());
            let container = Rc::downgrade(&modules);
            let obstacles = GraphwarObstacleManager::new(&mut handler, queue, container.clone());
            modules.borrow_mut().add_module(positions.clone());
            modules.borrow_mut().add_module(obstacles.clone());
            for round in rounds {
                obstacles.borrow().clear_obstacles();
                for &[x, y, r] in round[0].obstacles.as_ref().unwrap() {
                    obstacles.borrow().add_obstacle([x, y], r);
                }
                for candidate in round {
                    attempts += 1;
                    for (id, x, y, r) in candidate.positions {
                        positions.borrow().set_position(id, [x, y, r].into());
                    }
                    let mut called = false;
                    let accept = layout.accepts(
                        level,
                        |id| {
                            let p = positions.borrow().get_position(id).unwrap();
                        let (x, y) = (p.pos_x, p.pos_y);
                            [x, y]
                        },
                        |xy| obstacles.borrow().is_obstacle(xy),
                        || {
                            called = true;
                            let paths = GraphwarPathCalculator::calculate_paths(&container);
                            assert_eq!(
                                &paths,
                                candidate.paths.as_ref().unwrap(),
                                "level_{level} attempt {attempts}"
                            );
                            move |id, goals: &[u32]| CampaignLayout::reaches(&paths, id, goals)
                        },
                    );
                    assert_eq!(called, candidate.paths.is_some());
                    assert_eq!(accept, candidate.accept, "level_{level} attempt {attempts}");
                    path_calls += usize::from(called);
                }
            }
        }
        assert_eq!((attempts, path_calls), (105, 100));
    }

    #[test]
    fn functions_table_is_exactly_the_forty_anchors() {
        // 40 个、地址严格递增、四类都非空 —— 防的是"抄错一行"。
        assert_eq!(FUNCTIONS.len(), 40);
        for w in FUNCTIONS.windows(2) {
            assert!(w[0].addr < w[1].addr, "{:#x} 之后是 {:#x}", w[0].addr, w[1].addr);
        }
        for role in [
            Role::Dispatch,
            Role::StartArm,
            Role::ObstaclePreset,
            Role::SecondClosure,
        ] {
            assert!(FUNCTIONS.iter().any(|f| f.role == role), "{role:?} 一个都没有");
        }
        // 40 = 1 分派 + 13 开场臂 + 6 预设闭包 + 20 第二闭包。
        // 缺口是**有锚才登记**造成的，不是漏：
        //   * 散布式的 4 个预设形参（0x49fe80/0x4a12f0/0x4a2410/0x4a2da0）没有 Location 锚
        //     ⇒ 只有第 0/1/2/3/12/16 关的预设闭包出现在这 40 个里；
        //   * 第 3 关的第二闭包 0x49f360 也没有锚。
        let count = |r: Role| FUNCTIONS.iter().filter(|f| f.role == r).count();
        assert_eq!(count(Role::Dispatch), 1);
        assert_eq!(count(Role::StartArm), 13);
        assert_eq!(count(Role::ObstaclePreset), 6);
        assert_eq!(count(Role::SecondClosure), 20);
        // 预设闭包恰好是"无障碍 3 + 中心单障碍 3"
        let mut preset_levels: Vec<u8> = FUNCTIONS
            .iter()
            .filter(|f| f.role == Role::ObstaclePreset)
            .filter_map(|f| f.level)
            .collect();
        preset_levels.sort_unstable();
        assert_eq!(preset_levels, vec![0, 1, 2, 3, 12, 16]);
        // 第二闭包除第 3 关外每关一个
        let mut closure_levels: Vec<u8> = FUNCTIONS
            .iter()
            .filter(|f| f.role == Role::SecondClosure)
            .filter_map(|f| f.level)
            .collect();
        closure_levels.sort_unstable();
        let expected: Vec<u8> = (0..LEVEL_COUNT as u8).filter(|l| *l != 3).collect();
        assert_eq!(closure_levels, expected);
        // 每个登记项的 level 都与 SETUPS 里对应的地址一致（防"关号抄错"）
        for f in FUNCTIONS.iter().filter_map(|f| f.level.map(|l| (f, l))) {
            let (entry, lvl) = f;
            let setup = &SETUPS[lvl as usize];
            match entry.role {
                Role::StartArm => assert_eq!(entry.addr, setup.start_fn, "关 {lvl} 的开场臂"),
                Role::ObstaclePreset => {
                    assert_eq!(entry.addr, setup.preset_fn, "关 {lvl} 的预设闭包")
                }
                Role::SecondClosure => assert_eq!(entry.addr, setup.second_fn, "关 {lvl} 的第二闭包"),
                Role::Dispatch => unreachable!(),
            }
        }
    }

    /// 每个 `start_fn` 要么就是某个独立函数的入口，要么落在分派函数体内（内联的 8 关）。
    #[test]
    fn start_arms_are_either_standalone_or_inlined_in_the_dispatch() {
        let dispatch_start = 0x499740u32;
        let dispatch_end = 0x49e570u32; // 分派函数之后的第一个函数入口
        for (i, s) in SETUPS.iter().enumerate() {
            let standalone = FUNCTIONS
                .iter()
                .any(|f| f.role == Role::StartArm && f.addr == s.start_fn);
            let inlined = s.start_fn > dispatch_start && s.start_fn < dispatch_end;
            assert!(standalone || inlined, "关卡 {i} 的 start_fn {:#x} 两者都不是", s.start_fn);
        }
        // 独立臂恰好 13 个（21 - 内联的 8 个）
        let standalone = SETUPS
            .iter()
            .filter(|s| {
                FUNCTIONS
                    .iter()
                    .any(|f| f.role == Role::StartArm && f.addr == s.start_fn)
            })
            .count();
        assert_eq!(standalone, 13);
    }

    #[test]
    fn save_round_trip_and_no_trailing_newline() {
        for level in 0..=MAX_LEVEL_INDEX {
            let text = encode_save(level);
            assert_eq!(text, format!("level_{level}"));
            assert!(!text.ends_with('\n'), "存档不许带尾换行");
            assert!(!text.ends_with('\r'));
            assert!(text.len() == 7 || text.len() == 8, "长度只能 7 或 8：{text:?}");
            assert_eq!(decode_save(Some(&text)), level, "往返必须相等");
        }
        assert_eq!(encode_save(0).len(), 7);
        assert_eq!(encode_save(20).len(), 8);
    }

    /// `docs/10` 附录 A 的用户实测：`echo 'level_20' > campaign.save`（9 字节）后进度归零。
    #[test]
    fn trailing_newline_makes_the_progress_zero() {
        assert_eq!(parse_level_key("level_20\n"), None, "\\n 让 parse::<u32>() 失败");
        assert_eq!(decode_save(Some("level_20\n")), 0, "所以读出来是 0，不是 20");
        assert_eq!(decode_save(Some("level_20 ")), 0);
        assert_eq!(decode_save(Some("")), 0);
        assert_eq!(decode_save(None), 0, "文件打不开也是 0");
        // 对照：干净的行才解析得出
        assert_eq!(decode_save(Some("level_20")), 20);
    }

    #[test]
    fn parse_is_last_segment_after_underscore() {
        assert_eq!(parse_level_key("level_0"), Some(0));
        assert_eq!(parse_level_key("level_20"), Some(20));
        assert_eq!(parse_level_key("level_007"), Some(7));
        assert_eq!(parse_level_key("anything_weird_9"), Some(9));
        assert_eq!(parse_level_key("_5"), Some(5));
        assert_eq!(parse_level_key("level_"), None);
        assert_eq!(parse_level_key("level_-1"), None);
        assert_eq!(parse_level_key("level_4294967296"), None, "u32 溢出");
        assert_eq!(
            parse_level_key("level_+3"),
            Some(3),
            "u32 接受前导 +（Rust 标准库行为，原版是同一个 parse）"
        );
    }

    #[test]
    fn write_is_monotonic() {
        // 只增不减
        assert_eq!(save_action(Some("level_3"), "level_5"), SaveAction::Write);
        assert_eq!(save_action(Some("level_5"), "level_5"), SaveAction::Skip);
        assert_eq!(save_action(Some("level_5"), "level_3"), SaveAction::Skip);
        // 文件不存在 / 解析不出来 ⇒ 写
        assert_eq!(save_action(None, "level_0"), SaveAction::Write);
        assert_eq!(save_action(Some(""), "level_0"), SaveAction::Write);
        assert_eq!(save_action(Some("garbage"), "level_0"), SaveAction::Write);
        // 新串坏、旧值好 ⇒ 不写（不用坏串覆盖好存档）
        assert_eq!(save_action(Some("level_3"), "level_9\n"), SaveAction::Skip);
        // save_level 是同一判定的封装
        assert_eq!(save_level(None, 0), Some("level_0".to_string()));
        assert_eq!(save_level(Some("level_7"), 3), None);
    }

    #[test]
    fn refresh_index_is_new_value_plus_one_clamped_to_20() {
        assert_eq!(refresh_index(0), 1);
        assert_eq!(refresh_index(19), 20);
        assert_eq!(refresh_index(20), 20, "cmp ebp, 0x14 的钳位");
        assert_eq!(refresh_index(u32::MAX), MAX_LEVEL_INDEX);
    }

    #[test]
    fn unlock_is_inclusive_and_bounded() {
        assert!(is_unlocked(0, 0));
        assert!(!is_unlocked(0, 1));
        assert!(is_unlocked(20, 20));
        assert!(!is_unlocked(20, 21));
    }
}

// ---------------------------------------------------------------------------
// 6. 关卡预览表。双端构造和查询见 tools/level_manager_oracle.py。
// ---------------------------------------------------------------------------

/// 〔观测〕槽步长 0x58，两个原版查询函数都返回槽首 +0x18。剩余 0x40 为值。
pub const LEVEL_DATA_SIZE: usize = 0x40;

/// 〔观测〕两个字符串分别在 +0x00、+0x18，可选上限在 +0x30，模式字在 +0x38。
/// 〔推断〕用拥有缓冲区的 String 表达三字的容量、指针和长度。
#[repr(C)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LevelData {
    pub title: String,
    pub description: String,
    pub turn_limit: Option<u32>,
    pub modes: crate::graphwar_campaign_control::LevelModes,
}

impl GraphwarLevelManager {
    /// 〔观测〕Linux 0x4ad380 / Android 0x404760 一次返回含 21 个键的 48 字节表。
    /// 复用静态常量，预览回合数从弹窗字段取，不能直接使用对局上限。
    pub fn new() -> Self {
        let mut levels = std::collections::HashMap::new();
        for level in &crate::graphwar_campaign_control::LEVEL_INFO {
            levels.insert(
                level.key.to_owned(),
                LevelData {
                    title: level.title.to_owned(),
                    description: level.description.to_owned(),
                    turn_limit: level.popup_turn_limit(),
                    modes: level.modes,
                },
            );
        }
        Self { levels }
    }

    /// 〔观测〕Linux 0x4a51c0 / Android 0x3fc6d4 复制查询键，按长度和内容查表。
    /// 命中返回表内的值地址，未命中返回空指针。
    pub fn get_level_data(&self, key: &str) -> Option<&LevelData> {
        let key = key.to_owned();
        self.levels.get(&key)
    }
}
