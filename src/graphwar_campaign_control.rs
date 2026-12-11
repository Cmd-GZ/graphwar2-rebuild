//! 原版 `src/graphwar_campaign_control.rs` —— **战役模式的关卡进度 + `campaign.save`**
//! + **21 关的参数表**（`level_info()` 的形状）。
//!
//! ## 定性（2026-12-11，Linux / arm64 / Windows 三平台反汇编 + Unicorn 真机对拍，`逐位`）
//!
//! 原版 `GraphwarCampaignControl` 为单字段结构（`root_node: Gd<Node>`，16 字节，外层包
//! `Rc<RefCell<GraphwarCampaignControl>>` 挂在 `GraphwarRootNode` 下），共 5 个方法
//! （Linux / arm64 将 `load_current_level` 内联进 `GraphwarRootNode::ready`，Windows 独立导出）：
//!
//! | 符号 | arm64 | 字节 | 谁调 | 行为（`逐位`：三平台反汇编 + `tools/campaign_control_oracle.py` 91 场景） |
//! |---|---|---|---|---|
//! | `get_level_as_int` | `0x392cc0` | 600 | `get_current_level`、`save_current_level` | `str::split('_')` 取末段再 `<u32 as FromStr>::from_str`；无效返回 `None`（**不 panic**） |
//! | `get_current_level` | `0x392f18` | 528 | `load_current_level`、`LocalPlayerManager::handle_player_info` | `open(READ=1)` → `get_as_text` → `get_level_as_int` → `close`；打不开直接返回 `None`（不 `close`） |
//! | `load_current_level` | （内联） | — | `GraphwarRootNode::ready` | 调 `get_current_level()`；`Some(n)` 传 `n.wrapping_add(1)`、`None` 传 `0` 给 `show_hide_campaign_levels` |
//! | `save_current_level` | `0x393128` | 1072 | 仅 `GraphwarRootNode::check_save_level`（无间接调用者） | 返回 `()`（非 `bool`）；先 `open(READ=1)` 单调判定，再 `open(WRITE=2)` + `store_string`（**无尾换行**）+ `close`；即使写打开失败仍解析 `level_name` 并调 `show_hide_campaign_levels(n.wrapping_add(1))` |
//! | `show_hide_campaign_levels` | `0x393558` | 660 | `load_current_level`、`save_current_level` | 循环 `i in 0..=20` 查 `level_{i}`（缺节点走 `Option::unwrap()` panic），仅调 **`CanvasItem::set_visible(i <= max_visible_level)`**（不改 `BaseButton::disabled`，也不钳位入参） |
//!
//! ## 它怎么表示"当前关卡"
//!
//! **存的是字符串，不是整数**：`get_current_level` 把整个存档文本读出来当关卡名用，
//! `get_level_as_int` 再从里面**抠最后一个 `_` 之后的十进制数**（`0x417ef0` 的
//! `str::split('_')` + `FromStr for u32` 内联，见 `docs/10` §1，`逐位`）。
//! 所以存档里就是 `level_<n>`，**0 基**、**无尾换行**（唯一调用方 `check_save_level` 传入的键来自
//! `CampaingLevelsButtons.gd` 写入的 `"level_" + str(i)`）。
//!
//! ## 本文件现在落了什么
//!
//! | 项 | 对应原版 | 证据档 |
//! |---|---|---|
//! | [`GraphwarCampaignControl`] + [`CampaignFileAccess`] / [`CampaignLevelNodes`]（5 个原版方法） | Linux `0x417ef0` / `0x418170` / `load_current_level` 内联 / `0x4183b0` / `0x418820` | **逐位**（`tools/campaign_control_oracle.py` 91 场景 vs `tests/campaign_control_truth.rs`） |
//! | [`LEVEL_INFO`]：21 关 × （障碍模式 / `min_count` / 士兵数 / 目标数 / Bot 难度 / 回合上限 / 标题+描述 / 模式四字节） + [`CampaignLevel::popup_turn_limit`] | `level_info()` = `0x4ad380` 的 21 分支 `match`；数值参数在 `start_level` 各分支 | **逐位 + 运行时**（`docs/10` §1 的 `S`/`C` 与 385 份回放 `R` 三源一致，21/21；`level_10` 弹窗 `LevelData` 回合上限为 `Some(4)` 而对局内为 `Some(6)`） |
//! | [`parse_level_key`] / [`encode_save`] / [`save_action`] / [`save_level`] / [`refresh_index`] / [`CampaignSave`] / [`CampaignProgress`] | 既有纯函数与兼容层 | **逐位**（兼容既有单测；与原版细节差异在各函数文档注明） |
//!
//! ⚠️ **与 `graphwar_level_manager.rs` 的重复**：`docs/10-campaign.md` §12.6 记着
//! `level_info()` 与 `campaign.save` 那一簇**没有 `panic::Location` 锚**，暂时挂在
//! `graphwar_level_manager.rs` 名下，并写明"`graphwar_campaign_control.rs` 落地时必须搬走"。
//! 两份由 `tests/campaign_data.rs` 的 `table_matches_level_manager_copy` 与
//! `save_cluster_matches_level_manager_copy` 钉住，删旧副本留待允许修改 `graphwar_level_manager.rs` 的任务。

/// 战役关卡数（`docs/10` §1 的三处独立证据，`逐位`）。
pub const CAMPAIGN_LEVEL_COUNT: u32 = 21;

// ===========================================================================
// 1. 21 关的参数表（`level_info()` = `0x4ad380` 的 21 个分支，形状照抄）
// ===========================================================================

/// 一关的**障碍预设**（原版 `.data.rel.ro` 里那一族 0x28 字节闭包记录，A 侧）。
///
/// `docs/10` §1：A 侧 `+0x20` 只有 6 种本体、3 种行为。
/// 与 `graphwar_level_generator::ObstacleMode` **同名同形**（原版本来是两个模块：
/// 预设闭包在关卡臂里，生成本体在 `graphwar_level_generator.rs`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ObstacleMode {
    /// 无障碍：只 `reset_mask`（`0x49e570`/`0x49eab0`/`0x4a93e0`）。用于 `level_0/1/16`。
    None,
    /// 中心单障碍：恰好 1 颗、位置恒 `(0,0)`、`r = u*5+3 ∈ [3,8)`
    /// （`0x49f1c0`/`0x49f370`/`0x4a5e80`）。用于 `level_2/3/12`。
    Center,
    /// 随机散布：`n = trunc(normal()*7+15)`，被 `min_count` 抬高（`0x3f1e50`）。
    /// `min_count` 是**下界不是定值**（§7.2 的运行时硬证据）。
    Scatter,
}

/// 一关的 4 个模式字节（`+0x38..+0x3b`），原样保存**那一个 `imm32`**。
///
/// 依据：每关分支里 `mov dword ptr [rsp + 0x58], <imm32>`（21 条：`0x4ad4dd`、
/// `0x4ad62c`、…、`0x4aefdf`），结构体基址 `[rsp+0x20]` ⇒ 落在 `+0x38..+0x3b`
/// （`docs/10` §1）。字段顺序与 `join_level_pop_up.tscn`
/// 的四个按钮同名同序，小端拆字节：`+0x38 = FunctionMode`、`+0x39 = TurnMode`、
/// `+0x3a = AxisMode`、`+0x3b = 时间档`。
///
/// 存 `imm32` 而不是四个字段，是为了让本表和二进制/文档**逐字节可对**；
/// 取字段用下面 4 个访问器。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LevelModes {
    /// `mov dword [rsp+0x58], imm32` 的那个 `imm32`（小端）。
    pub mode_word: u32,
}

impl LevelModes {
    /// `+0x38` FunctionMode：0 = f(x)，1 = 微分方程（`level_16..20` 是 1）。
    pub fn function(self) -> u8 {
        (self.mode_word & 0xff) as u8
    }

    /// `+0x39` TurnMode：0 = SequentialTurns，1 = SimultaneousTurns
    /// （恰好 `level_11` 与 `level_14`，与描述 "firing simultaneously" 2/2 一致）。
    pub fn turn(self) -> u8 {
        ((self.mode_word >> 8) & 0xff) as u8
    }

    /// `+0x3a` AxisMode：**3 = EveryUnit（最密）、2 = EveryFive、1 = OnlyMain、0 = NoAxis**。
    /// 运行时 `AxisModeInfo` 的名字与数字 21/21 一一对应（`docs/10-campaign.md` §4）。
    pub fn axis(self) -> u8 {
        ((self.mode_word >> 16) & 0xff) as u8
    }

    /// `+0x3b` 时间档，21/21 恒 `5`（= `TimerInf`）。
    ///
    /// 证据档取 **观测**：运行时 `TimeModeInfo` 21/21 都是 `TimerInf`，与 `0x05` 同向。
    /// ⚠️ 三份材料的档位不一致，本轮**就低不就高**：
    /// * `docs/10` §1 / §8 第 6 条：**推断 → 观测**
    ///   （缺 `0x442aa0` 内对该字节的消费者）；
    /// * `docs/10-campaign.md` §7 第 6 条：**观测**（"仍缺 5 = TimerInf 枚举值的直接证据"）；
    /// * `src/graphwar_level_manager.rs` 的 `LevelModes::time_byte` 注释：声称 **逐位**
    ///   （依据是 `graphwar_setup_control` 的时间档名字表第 11 项）。
    ///
    /// 本轮没有二进制可复核，无法判定哪一份对。差异登记在 `docs/10-campaign.md` §16.6。
    pub fn time(self) -> u8 {
        ((self.mode_word >> 24) & 0xff) as u8
    }
}

/// 一关的敌方 Bot。
///
/// 原版有**两个不同的量**，别混：
/// * `difficulty` = `bot_added_event`(tag 10) 载荷第 3 个 u32，取自开场臂的立即数。
///   取值 `3 / 25 / 50 / 100 / 250`（`docs/10` §1、§12.4）。
///   与 `docs/AI.md` 六档表的映射是 **推断**，且 `level_11` 的 `50` **对不上任何一列**
///   （§12.4 明写"有一处对不上，不圆"）。
/// * `tier` = 运行时 `SkinGraphicsInfo` 里的 `bot_N` 皮肤号（`R` 列）。
///   它和 `difficulty` **不同向**：`bot_3` 同时出现在 50 与 100。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BotOpponent {
    /// `bot_added_event` 载荷里的难度值（立即数）。
    pub difficulty: u32,
    /// `bot_N` 皮肤的 `N`（运行时观测）。
    pub tier: u8,
}

/// `level_info()` 的一条记录（21 条）。
///
/// 原版 72 字节 `LevelData` 在 `+0x30..+0x38` 存放 `Option<u32>`（判别字 `+0x30`、
/// 载荷 `+0x34`），由 `GraphwarRootNode::process_button_pressed` 填充 `JoinLevelPopUp`
/// 的 `TimeModeButton` 消费（`逐位`）。其中 20 关与对局内 [`Self::turn_limit`] 一致，
/// 唯独 `level_10` 原版弹窗字段写死 `Some(4)` 而对局 `start_level` 给 `Some(6)`；
/// 弹窗渲染请调用 [`Self::popup_turn_limit`] / [`Self::join_level_time_display`]。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CampaignLevel {
    /// 0 基下标：同时是 `level_<index>` 与 `Level <index>` 里的那个数字。
    /// ⚠️ `docs/10` §1 的表格用的是 **1..21** 的"关号"，
    /// 与本字段的关系是 `关号 = index + 1`。
    pub index: u8,
    /// 命令分派用的键：`level_0` … `level_20`（`0x499740` 里 21 条比较）。
    pub key: &'static str,
    /// 界面标题：`Level 0` … `Level 20`（21/21 逐字节精确，无副标题）。
    pub title: &'static str,
    /// 描述原文（`.rodata`，**未做任何改写**；`level_16` 的 `writting` 是原版自带的拼写，
    /// 数据里有 251 字节）。
    pub description: &'static str,
    /// 障碍预设（§12.2 的 A 侧闭包）。
    pub obstacles: ObstacleMode,
    /// 散布式的个数**下界** `min_count`（`if n <= min_count { n = min_count }`）。
    /// 非散布式一律 0：`None` 本来就没有障碍，`Center` 的"恰好 1 颗"由生成本体自己保证
    /// （与 `graphwar_level_generator::ObstacleParams::min_count` 的约定一致）。
    pub min_count: u32,
    /// `0x476320(mgr, player, N)` 的 `edx` 立即数 = 该关我方士兵数。
    pub soldiers: u32,
    /// `0x46f310(team)` 的调用次数 = 该关目标数（每个目标建在 `Team2`、名 `"target"`）。
    pub targets: u32,
    /// 敌方 Bot；`None` = 该关没有对手。
    pub bot: Option<BotOpponent>,
    /// `turn_limit_info`（tag 57）载荷 `(1, N)` 的 `N`；`None` = **无上限**。
    /// 载荷第一个 u32 恒为 `1`，含义**未知**（`docs/10` §1 第 14 条），
    /// 故不建模。
    pub turn_limit: Option<u32>,
    /// `+0x38..+0x3b` 那 4 个字节。
    pub modes: LevelModes,
}

/// `JoinLevelPopUp` 的 `TimeModeButton` 显示状态（`GraphwarRootNode::process_button_pressed`，`逐位`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum JoinLevelTimeDisplay {
    /// `LevelData.turn_limit = Some(n)`：先 `Object::call("set_button_icon", &[Variant::nil()])`
    /// 清空图标，再 `Button::set_text(&n.to_string())`（由原版 `TurnLimitText.gd` 格式化显示）。
    TurnLimit(u32),
    /// `LevelData.turn_limit = None`：`Button::set_button_icon(texture_loader.time[mode_time])`，
    /// 再 `Button::set_text("")`。
    TimeIcon(u8),
}

impl CampaignLevel {
    /// 描述的字节数。原版每关分支里 `mov qword ptr [rsp + 0x38], <len>` 的立即数
    /// 必须等于它 —— 21/21 的**逐位**自校验（§4.2 的长度列、§9 的判据）。
    pub fn description_len(&self) -> usize {
        self.description.len()
    }

    /// 该关是否有对手（8 关：`level_5/9/11/14/15/18/19/20`）。
    pub fn has_opponent(&self) -> bool {
        self.bot.is_some()
    }

    /// `JoinLevelPopUp` 弹窗读取的 `LevelData.turn_limit`（`+0x30..+0x38`，`逐位`）。
    ///
    /// Linux 与 Windows 原版二进制在 `level_10` 上均写入 `Some(4)`（与对局 `start_level`
    /// 的 `Some(6)` 不同）；其余 20 关与 [`Self::turn_limit`] 完全一致。
    pub const fn popup_turn_limit(&self) -> Option<u32> {
        if self.index == 10 {
            Some(4)
        } else {
            self.turn_limit
        }
    }

    /// 按原版 `GraphwarRootNode::process_button_pressed` 规则返回 `TimeModeButton` 渲染动作（`逐位`）。
    pub const fn join_level_time_display(&self) -> JoinLevelTimeDisplay {
        match self.popup_turn_limit() {
            Some(n) => JoinLevelTimeDisplay::TurnLimit(n),
            None => JoinLevelTimeDisplay::TimeIcon(((self.modes.mode_word >> 24) & 0xff) as u8),
        }
    }
}

const fn modes(mode_word: u32) -> LevelModes {
    LevelModes { mode_word }
}

const fn bot(difficulty: u32, tier: u8) -> Option<BotOpponent> {
    Some(BotOpponent { difficulty, tier })
}

/// **21 关全参数表**，顺序 = `level_0` … `level_20`（0 基）。
///
/// 每一行都逐条抄自 `docs/10` §1 **§7.1**（"关" 列是 1..21），
/// 行末注明该行用到的证据短码：
/// * `S` = `start_level` 分支里的**立即数**（地址可指认）；
/// * `C` = `.data.rel.ro` 的**闭包预设记录**（地址可指认）；
/// * `R` = **运行时真值**（385 份 replay，§12.5，与 `S`/`C` 独立）；
/// * 模式四字节见 §4.3（21 条 `mov dword [rsp+0x58], imm32`）。
///
/// `S`/`C` 与 `R` 两边都对上的格子才是"逐位验证 + 运行时"；只有单边的见 §7.1 的脚注。
/// 表与文档的逐项对应由 `tests/campaign_data.rs` 断言（21 关 × 7 个参数逐字段）。
pub const LEVEL_INFO: [CampaignLevel; 21] = [
    // ==== 关 1 / level_0：无障碍，1 兵 1 靶，无对手，无回合上限 ====
    // 〔118 §7.1 第 1 行：障碍 C 0x95a350/0x95a378 + R 0；士兵 S edx=1 + R 1；
    //   目标 S 1 次 add_target + R 1；Bot 无〔R〕；回合上限 无〔S；R〕；模式 0/0/3〕
    CampaignLevel {
        index: 0,
        key: "level_0",
        title: "Level 0",
        description: "Write a function of x to hit the target.",
        obstacles: ObstacleMode::None,
        min_count: 0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: None,
        modes: modes(0x0503_0000),
    },
    // ==== 关 2 / level_1：无障碍，回合上限 5 ====
    // 〔118 §7.1 第 2 行：障碍 C + R 0；士兵 S + R 1；目标 S + R 1；回合上限 S (1,5) + R 5〕
    CampaignLevel {
        index: 1,
        key: "level_1",
        title: "Level 1",
        description: "A constant is always added to your function. You can see it on the bottom right corner of the screen. It makes sure the function is shot by your soldier.",
        obstacles: ObstacleMode::None,
        min_count: 0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        modes: modes(0x0503_0000),
    },
    // ==== 关 3 / level_2：中心单障碍，回合上限 5 ====
    // 〔118 §7.1 第 3 行：障碍 C 0x49f1c0 + R 1 个 @(0,0) r=3.34；回合上限 S + R 5〕
    CampaignLevel {
        index: 2,
        key: "level_2",
        title: "Level 2",
        description: "There are obstacles in the cartesian plane that don't let your function go through. Try to make a function that goes around them.",
        obstacles: ObstacleMode::Center,
        min_count: 0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        modes: modes(0x0503_0000),
    },
    // ==== 关 4 / level_3：中心单障碍，2 兵 3 靶，回合上限 10 ====
    // 〔118 §7.1 第 4 行：障碍 C 0x49f370 + R r=4.81/6.75；士兵 S edx=2 + R 2；
    //   目标 S 3 次 + R 3；回合上限 S + R 10。描述只讲士兵 ⇒ §7.3 记为"描述未覆盖"〕
    CampaignLevel {
        index: 3,
        key: "level_3",
        title: "Level 3",
        description: "You now have multiple soldiers in your team. At each turn you will shoot from a different one.",
        obstacles: ObstacleMode::Center,
        min_count: 0,
        soldiers: 2,
        targets: 3,
        bot: None,
        turn_limit: Some(10),
        modes: modes(0x0503_0000),
    },
    // ==== 关 5 / level_4：散布 min_count=15，回合上限 10 ====
    // 〔118 §7.1 第 5 行：障碍 C 0x49fe80（esi=15）+ R 15 个；回合上限 S (1,10) + R 10〕
    CampaignLevel {
        index: 4,
        key: "level_4",
        title: "Level 4",
        description: "Try going around a plane with more obstacles.",
        obstacles: ObstacleMode::Scatter,
        min_count: 15,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(10),
        modes: modes(0x0503_0000),
    },
    // ==== 关 6 / level_5：散布 min_count=5，2 兵 0 靶，Bot 难度 3 / bot_0，无回合上限 ====
    // 〔118 §7.1 第 6 行：障碍 C 0x4a12f0 + R 17 个；目标 0〔R；S 无 add_target〕；
    //   Bot 有×1 档 0〔S 难度值 3；R〕；回合上限 无〔S；R〕〕
    CampaignLevel {
        index: 5,
        key: "level_5",
        title: "Level 5",
        description: "Play against an opponent that shoots back.",
        obstacles: ObstacleMode::Scatter,
        min_count: 5,
        soldiers: 2,
        targets: 0,
        bot: bot(3, 0),
        turn_limit: None,
        modes: modes(0x0503_0000),
    },
    // ==== 关 7 / level_6：散布 min_count=10，1 兵 2 靶，回合上限 6 ====
    // 〔118 §7.1 第 7 行：障碍 C 0x4a2410 + R 17 个；目标 S 2 次 + R 2；回合上限 S (1,6) + R 6〕
    CampaignLevel {
        index: 6,
        key: "level_6",
        title: "Level 6",
        description: "You must hit these targets in a single shot to destroy them.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        modes: modes(0x0503_0000),
    },
    // ==== 关 8 / level_7：散布 min_count=6，回合上限 1（"first try"） ====
    // 〔118 §7.1 第 8 行：障碍 C 0x4a2da0（esi=6）+ R 16 个；回合上限 S (1,1) + R 1〕
    CampaignLevel {
        index: 7,
        key: "level_7",
        title: "Level 7",
        description: "Destroy your target in your first try.",
        obstacles: ObstacleMode::Scatter,
        min_count: 6,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(1),
        modes: modes(0x0503_0000),
    },
    // ==== 关 9 / level_8：散布 min_count=10，1 兵 3 靶，回合上限 6 ====
    // 〔118 §7.1 第 9 行：障碍 C 0x4a2410 + R 16 个；目标 S 3 次 + R 3；回合上限 S + R 6；
    //   描述在 .rodata 的另一段 0x1bcaa0（§4.2 注）〕
    CampaignLevel {
        index: 8,
        key: "level_8",
        title: "Level 8",
        description: "Hit all targets in a single shot to destroy them.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 1,
        targets: 3,
        bot: None,
        turn_limit: Some(6),
        modes: modes(0x0503_0000),
    },
    // ==== 关 10 / level_9：散布 min_count=5，3 兵 0 靶，Bot 难度 25 / bot_2，无回合上限 ====
    // 〔118 §7.1 第 10 行：障碍 C 0x4a12f0 + R 15/17 个；士兵 S edx=3 + R 3；
    //   Bot 有×1 档 2〔S 25；R〕；回合上限 无〔S；R〕〕
    CampaignLevel {
        index: 9,
        key: "level_9",
        title: "Level 9",
        description: "Play against a smarter opponent.",
        obstacles: ObstacleMode::Scatter,
        min_count: 5,
        soldiers: 3,
        targets: 0,
        bot: bot(25, 2),
        turn_limit: None,
        modes: modes(0x0503_0000),
    },
    // ==== 关 11 / level_10：散布 min_count=10，axis 降到 2（"finer grid lines are gone"） ====
    // 〔118 §7.1 第 11 行：障碍 C 0x4a2410 + R 10/13 个；目标 S 2 次 + R 2；
    //   回合上限 S (1,6) + R 6；模式 0/0/2〕
    CampaignLevel {
        index: 10,
        key: "level_10",
        title: "Level 10",
        description: "Hit all targets in a single shot to destroy them. The finer grid lines are gone.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        modes: modes(0x0502_0000),
    },
    // ==== 关 12 / level_11：散布 min_count=5，3 兵 0 靶，turn=1（同时开火），Bot 难度 50 / bot_3 ====
    // 〔118 §7.1 第 12 行：障碍 C 0x4a12f0 + R 15 个；Bot 有×1 档 3〔S 50；R〕；
    //   回合上限 无；模式 0/1/2。⚠️ 难度 50 与 docs/AI.md 六档表对不上（§12.4）〕
    CampaignLevel {
        index: 11,
        key: "level_11",
        title: "Level 11",
        description: "Play against an opponent on a plane with fewer grid lines. You and the opponent are also firing simultaneously.",
        obstacles: ObstacleMode::Scatter,
        min_count: 5,
        soldiers: 3,
        targets: 0,
        bot: bot(50, 3),
        turn_limit: None,
        modes: modes(0x0502_0100),
    },
    // ==== 关 13 / level_12：中心单障碍，axis 1，回合上限 5 ====
    // 〔118 §7.1 第 13 行：障碍 C 0x4a5e80 + R 1 个 @(0,0) r=5.69；
    //   回合上限 S (1,5) + R 5；模式 0/0/1〕
    CampaignLevel {
        index: 12,
        key: "level_12",
        title: "Level 12",
        description: "Most grid lines are gone. Try hitting a target.",
        obstacles: ObstacleMode::Center,
        min_count: 0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        modes: modes(0x0501_0000),
    },
    // ==== 关 14 / level_13：散布 min_count=10，2 靶，回合上限 5 ====
    // 〔118 §7.1 第 14 行：障碍 C 0x4a2410 + R 12/27 个；目标 S 2 次 + R 2；回合上限 S + R 5〕
    CampaignLevel {
        index: 13,
        key: "level_13",
        title: "Level 13",
        description: "Destroy two targets in a single shot.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(5),
        modes: modes(0x0501_0000),
    },
    // ==== 关 15 / level_14：散布 min_count=5，4 兵 0 靶，turn=1，Bot 难度 100 / bot_3 ====
    // 〔118 §7.1 第 15 行：障碍 C 0x4a12f0 + R 21 个；士兵 S edx=4 + R 4；
    //   Bot 有×1 档 3〔S 100；R〕；回合上限 无；模式 0/1/1〕
    CampaignLevel {
        index: 14,
        key: "level_14",
        title: "Level 14",
        description: "Play against an opponent with almost no grids.",
        obstacles: ObstacleMode::Scatter,
        min_count: 5,
        soldiers: 4,
        targets: 0,
        bot: bot(100, 3),
        turn_limit: None,
        modes: modes(0x0501_0100),
    },
    // ==== 关 16 / level_15：散布 min_count=10，5 兵 0 靶，axis 0，Bot 难度 250 / bot_4 ====
    // 〔118 §7.1 第 16 行：障碍 C 0x4a2410 + R 10…29 个；士兵 S edx=5 + R 5；
    //   Bot 有×1 档 4〔S 250；R〕；回合上限 无；模式 0/0/0〕
    CampaignLevel {
        index: 15,
        key: "level_15",
        title: "Level 15",
        description: "The main axes are gone. The opponent is smarter than ever.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 5,
        targets: 0,
        bot: bot(250, 4),
        turn_limit: None,
        modes: modes(0x0500_0000),
    },
    // ==== 关 17 / level_16：无障碍，func=1（微分方程），1 兵 1 靶，无回合上限 ====
    // 〔118 §7.1 第 17 行：障碍 C 0x95d358 + R 0；回合上限 无〔S；R〕；模式 1/0/3〕
    CampaignLevel {
        index: 16,
        key: "level_16",
        title: "Level 16",
        description: "You are now writting a differential equation instead of a function. Write a differential equation in terms of x and y. Your shot will be the solution to the differential equation using the position of the soldier that shot it as the initial condition.",
        obstacles: ObstacleMode::None,
        min_count: 0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: None,
        modes: modes(0x0503_0001),
    },
    // ==== 关 18 / level_17：散布 min_count=10，1 兵 2 靶，回合上限 6 ====
    // 〔118 §7.1 第 18 行：障碍 C 0x4a2410 + R 10 个；目标 S 2 次 + R 2；
    //   回合上限 S (1,6) + R 6；模式 1/0/3〕
    CampaignLevel {
        index: 17,
        key: "level_17",
        title: "Level 17",
        description: "You must hit both targets in a single shot with a differential equation to destroy them.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        modes: modes(0x0503_0001),
    },
    // ==== 关 19 / level_18：散布 min_count=10，3 兵 0 靶，Bot 难度 100 / bot_3 ====
    // 〔118 §7.1 第 19 行：障碍 C 0x4a2410 + R 14/15/23/29 个；Bot 有×1 档 3〔S 100；R〕〕
    CampaignLevel {
        index: 18,
        key: "level_18",
        title: "Level 18",
        description: "Fight an opponent with differential equations.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 3,
        targets: 0,
        bot: bot(100, 3),
        turn_limit: None,
        modes: modes(0x0503_0001),
    },
    // ==== 关 20 / level_19：散布 min_count=10，4 兵 0 靶，axis 1，Bot 难度 100 / bot_3 ====
    // 〔118 §7.1 第 20 行：障碍 C 0x4a2410 + R 10…25 个；士兵 S edx=4 + R 4；
    //   Bot 有×1 档 3〔S 100；R〕；模式 1/0/1〕
    CampaignLevel {
        index: 19,
        key: "level_19",
        title: "Level 19",
        description: "Fight an opponent with differential equations with less grid lines.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 4,
        targets: 0,
        bot: bot(100, 3),
        turn_limit: None,
        modes: modes(0x0501_0001),
    },
    // ==== 关 21 / level_20：散布 min_count=15，5 兵 0 靶，axis 0，Bot 难度 250 / bot_4 ====
    // 〔118 §7.1 第 21 行：障碍 C 0x49fe80 + R 15…31 个；士兵 S edx=5 + R 5；
    //   Bot 有×1 档 4〔S 250；R〕；回合上限 无；模式 1/0/0〕
    CampaignLevel {
        index: 20,
        key: "level_20",
        title: "Level 20",
        description: "Fight an opponent with differential equations and no grid lines.",
        obstacles: ObstacleMode::Scatter,
        min_count: 15,
        soldiers: 5,
        targets: 0,
        bot: bot(250, 4),
        turn_limit: None,
        modes: modes(0x0500_0001),
    },
];

/// 按**关卡下标**（0 基，= 二进制里的 `level_<n>`）查一关；越界 `None`。
///
/// 这就是 `level_info()`（`0x4ad380`）的查询语义：原版是一个 21 分支的 `match`，
/// 这里换成查表，返回同一份记录。
pub fn level_info(index: usize) -> Option<&'static CampaignLevel> {
    LEVEL_INFO.get(index)
}

/// 按**命令键**（`level_0` … `level_20`）查一关；不认识 `None`。
///
/// 对应 `0x499740` 里那 21 条字符串比较 —— 7 字节键（`level_0..9`）逐条 `xor`/`or`，
/// 8 字节键（`level_10..20`）11 条 `movabs`+`cmp`（`docs/10` §1）。
pub fn level_info_by_key(key: &str) -> Option<&'static CampaignLevel> {
    LEVEL_INFO.iter().find(|lv| lv.key == key)
}

// ===========================================================================
// 2. `campaign.save`：读 / 写 / 单调 / 刷新下标
// ===========================================================================

/// `campaign.save` 的路径常量：`.rodata 0x1bfe28`，长度 `0x14` = 20（`逐位`）。
pub const CAMPAIGN_SAVE_PATH: &str = "user://campaign.save";

/// 解析 `level_<n>`（`0x417ef0` 的等价实现）。
///
/// 语义（`逐位`，`docs/10` §1）：
/// `str::split('_')` 之后**取最后一段**，再 `parse::<u32>()`。
/// 所以 `level_20` → `Some(20)`、`level_0` → `Some(0)`、`anything_7` → `Some(7)`。
///
/// **不宽容，这正是原版的行为**：`parse::<u32>()` **不跳过空白**，`"level_20\n"`
/// 的最后一段是 `"20\n"` ⇒ 解析失败 ⇒ 进度读成 0。用户实测：`echo 'level_20' >`
/// 写出来的 9 字节文件让进度归零（`docs/10` §1 附录 A）。
/// 写文件时多一个换行，玩家的进度就没了 —— 这是本项目的一条**逐位要求**。
pub fn parse_level_key(text: &str) -> Option<u32> {
    text.rsplit('_').next()?.parse::<u32>().ok()
}

/// 从关卡标识里抠整数（`get_level_as_int`，`0x392cc0` / x86 的 `0x417ef0`，`逐位`）。
///
/// 与 [`parse_level_key`] 及 [`GraphwarCampaignControl::get_level_as_int`] 同语义
/// （取最后一个 `_` 之后的十进制 `u32`）。解析失败在原版同样返回 `None`（**不 panic**；
/// `get_current_level` / `save_current_level` 中的 `unwrap_failed` 属于 `GString::to_string()` 的
/// `Display::fmt`）。保留自由函数名以兼容既有验收。
pub fn get_level_as_int(level: &str) -> Option<u32> {
    GraphwarCampaignControl::get_level_as_int(level)
}

/// 生成存档内容（`0x4183b0` 交给 `store_string` 的那个串）。
///
/// **没有尾换行**：`FileAccess::store_string` 只写字符串本身，不加换行
/// （`.rodata` 里 `FileAccess` 的被引用方法名只有 `store_string` / `get_file_as_bytes` /
/// `open`，**没有** `store_line`，见 §3.1.1）。所以长度必须恰好是
/// 7（`level_9`）或 8（`level_10`）。
pub fn encode_save(level: u32) -> String {
    format!("level_{level}")
}

/// 写不写？`0x4183b0` 的那段判定，逐条照搬。
///
/// 反汇编（`0x418554`…`0x4185b7`，`docs/10-campaign.md` §12.4 的**补正版**）：
///
/// ```text
/// ok_new, new = parse(要写的串)          // 0x418554 → ebx = ok1, ebp = new
/// ok_old, old = parse(文件现有内容)      // 0x418563 → ecx/eax = ok2, edx = old
/// 0x418570  or (!ok1), (!ok2); je 0x4185b3   // 两个都成功 → 去比较
/// 0x418574  cmp ok2, 1; jne 0x4185b7         // 旧值无效 → 写
/// 0x418579                                    // 旧值有效但新串无效 → 不写
/// 0x4185b3  cmp new, old; jbe 0x418579        // new <= old → 不写
/// 0x4185b7                                    // 写（0x41860f open mode=2 / 0x418647 store_string）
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

/// [`text_after_clearing`](CampaignSave::text_after_clearing) 的一次调用等价物：
/// 该写就返回要落盘的字符串，否则 `None`。
///
/// `existing` 是 `campaign.save` 的当前内容（`None` = 文件不存在）。
pub fn save_level(existing: Option<&str>, level: u32) -> Option<String> {
    let text = encode_save(level);
    match save_action(existing, &text) {
        SaveAction::Write => Some(text),
        SaveAction::Skip => None,
    }
}

/// 兼容既有逻辑的"饱和钳位到最后一关"刷新下标：`min(n.saturating_add(1), 20)`。
///
/// **与原版机器码的精确差异（`逐位`）**：
/// 原版 `save_current_level` 与 `load_current_level` 实际向 `show_hide_campaign_levels`
/// 传入未钳位的 `n.wrapping_add(1)`；`show_hide_campaign_levels` 内部循环 `i in 0..=20`
/// （`cmp ebp, 20` 是 `RangeInclusive` 循环上界而非入参钳位），对每个按钮调用
/// **`CanvasItem::set_visible(i <= max_visible_level)`**（不调用 `BaseButton::set_disabled`）。
/// 对于 `0..=20` 范围内的有效关卡，`min(n + 1, 20)` 给出最高可玩关卡下标，保留本函数以兼容
/// [`CampaignSave::highest_playable_level`] 与 `tests/campaign_data.rs`；原版逐位控制器请用
/// [`GraphwarCampaignControl::show_hide_campaign_levels`]。
pub fn refresh_index(new_level: u32) -> u32 {
    new_level.saturating_add(1).min(CAMPAIGN_LEVEL_COUNT - 1)
}

/// `campaign.save` 的内存模型：**只增不减**的一个进度标量。
///
/// 语义（`docs/10` §1 + 附录 A，`逐位` + 用户实测）：
/// * 文件内容恰好是 `level_<n>`，**0 基**，**无尾换行**；
/// * `n` = **最后通关的那一关**（打完第 1 关写的是 `level_0`，不是 `level_1`）；
/// * **只增不减**：新值 ≤ 旧值直接返回，不动文件；
/// * **启动时不创建**：没有进度就没有要写的内容（[`CampaignSave::text`] 返回 `None`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct CampaignSave {
    /// 最后通关的关卡下标（0 基）；`None` = 没有存档 / 解析失败。
    pub last_cleared: Option<u32>,
}

impl CampaignSave {
    /// 读存档（`0x418170` 的等价实现）。`content` 为 `None` = 文件打不开（不存在）。
    ///
    /// 打不开或解析失败都落到 `last_cleared: None` —— **这是原版的选择**（`0x418170`
    /// 打开失败返回 `(0, 0)`），不是我们加的容错。
    pub fn from_text(content: Option<&str>) -> Self {
        Self {
            last_cleared: content.and_then(parse_level_key),
        }
    }

    /// 该写进文件的内容；`None` = 无进度 ⇒ **不要在启动时创建文件**。
    pub fn text(&self) -> Option<String> {
        self.last_cleared.map(encode_save)
    }

    /// 通关第 `level` 关之后**该写进文件的内容**；单调，不该写则 `None`。
    ///
    /// **只算不改**：写盘成功之后，调用方才把 `self.last_cleared` 前移（写盘失败时进度
    /// 不能自己前进）—— 与原版 `0x4183b0` 的形状一致：先判定，再 `open(mode=2)` +
    /// `store_string`，最后才用新值刷新按钮（`0x418820(self, n+1)`）。
    pub fn text_after_clearing(&self, level: u32) -> Option<String> {
        let existing = self.text();
        save_level(existing.as_deref(), level)
    }

    /// 解锁到的最靠后的关卡下标（0 基，**含**）。
    ///
    /// `last_cleared = n` ⇒ `0..=n` 都通关了；`load_current_level` / `save_current_level`
    /// 均以 `n + 1` 调用 `show_hide_campaign_levels`，把 `level_0..=level_(n+1)` 的
    /// `CanvasItem::set_visible` 设为 `true`（`逐位`）。
    pub fn highest_playable_level(&self) -> u32 {
        match self.last_cleared {
            Some(n) => refresh_index(n),
            // 没有存档：`load_current_level` 传入 0，只显示 `level_0`。
            None => 0,
        }
    }

    /// 第 `level`（0 基）关是否已解锁。
    pub fn is_level_unlocked(&self, level: u32) -> bool {
        level <= self.highest_playable_level() && level < CAMPAIGN_LEVEL_COUNT
    }
}

/// 已解锁进度（`get_current_level` 的结果形状）。
///
/// 原版返回的是**字符串**（整个存档文本），这里换成整数是因为
/// 所有调用方都只是拿它去 `show_hide_campaign_levels` 比较。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct CampaignProgress {
    /// 已解锁的最高关（0 = 一关都没过）。
    pub unlocked_through: u32,
}

impl CampaignProgress {
    /// 存档文本 → 进度。解析失败（含**尾换行**）一律当 0 —— 与原版一致（附录 A）。
    pub fn from_save_text(text: &str) -> Self {
        Self {
            unlocked_through: get_level_as_int(text).unwrap_or(0),
        }
    }

    /// 兼容既有验收 `campaign_visibility_follows_progress` 的 1 基可见性判据。
    ///
    /// 原版 `show_hide_campaign_levels` 为 **0 基**（`level_0..=level_20`，`i <= max_visible_level`，
    /// 其中 `max_visible_level = last_cleared.map(|n| n.wrapping_add(1)).unwrap_or(0)`），
    /// 直接调用 `CanvasItem::set_visible`（`逐位`）。
    pub fn is_level_visible(&self, level: u32) -> bool {
        level >= 1 && level <= CAMPAIGN_LEVEL_COUNT && level <= self.unlocked_through + 1
    }
}

// ---------------------------------------------------------------------------
// 5. 两个**文件层**方法（2026-11-28 T109 落码；此前只有"纯函数"半边）
//
// 原版这两个方法是 `GraphwarCampaignControl` 上真正碰文件的两个函数，**体内没有
// `panic::Location`** ⇒ 一直不在 527 分母里（`fixtures/denom_outside.tsv` 判 real-missing）。
// 它们把上面第 2 节那些纯函数串成 I/O 流程，所以这里落的是**流程 + 实参**，
// `FileAccess` 本身按本模块既有口径**注入**（同 `load_games` 注入 `DirAccess`）。
// ---------------------------------------------------------------------------

/// `get_current_level`（arm64 **`0x392f18`** / **528** B）：读存档 → 解析出当前关卡。
///
/// 逐条指令（`llvm-objdump --triple=aarch64 --start-address=0x392f18`）：
///
/// ```text
/// 0x392f2c  adrp 0x19a000 + 0x392f30 add #0x738 ⇒ x0 = .rodata 0x19a738 = "user://campaign.save"
/// 0x392f38  mov w1,#0x14 (=20 = 路径长度)   0x392f3c mov w2,#0x1 (=1 = READ)
/// 0x392f40  bl FileAccess::open
/// 0x392f48  cmp x8,#1 / b.ne 0x393060        ⇒ 打开失败：0x393060 mov w19,wzr（= None）
/// 0x392f68  bl RawGd::check_rtti("upcast_ref") ; 0x392f70 bl FileAccess::get_as_text
/// 0x392fb8  bl get_level_as_int              ⇒ 返回两个机器字（Option<u32>）
/// 0x392fc4..0x392fd4 dealloc 文本 ; 0x393014 bl FileAccess::close
/// 0x393034 bl RefCounted::unreference        ⇒ 关句柄（与 replay_reader 同形状）
/// ```
///
/// 返回 `Option<u32>`（`w0` = 判别字、`w1` = 载荷；打开失败时 `w0 = 0` = `None`）。
///
/// `existing` = `campaign.save` 的当前内容（`None` = 打不开 / 不存在）。
pub fn get_current_level(existing: Option<&str>) -> Option<u32> {
    // 0x392f48 的打开失败臂 ⇒ None（**不是** 0：原版返回的是 Option 的判别字 0）
    let text = existing?;
    get_level_as_int(text) // 0x392fb8
}

/// `save_current_level` 的纯函数写盘判定兼容入口（保留给 `tests/denom_rest_p4.rs`）。
///
/// **与原版签名的精确关系（`逐位`）**：
/// 原版 `GraphwarCampaignControl::save_current_level(&mut self, level_name: &String)`
/// 返回 **`()`** 而非 `bool`（arm64 `eor w21, w26, #1` / x86 `xor $1, %bpl` 是
/// `Option<GString>` 的栈 drop 标志，不作为返回值）。
/// 完整的原版读→判定→写→刷按钮控制器实现见 [`GraphwarCampaignControl::save_current_level`]。
pub fn save_current_level(existing: Option<&str>, new_text: &str) -> bool {
    save_action(existing, new_text) == SaveAction::Write
}

// ===========================================================================
// 3. 原版 `GraphwarCampaignControl` 控制器与 5 个原版方法（`逐位`）
// ===========================================================================

/// `FileAccess::open` 模式实参（Godot `ModeFlags` 数值，`逐位`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u32)]
pub enum CampaignFileMode {
    Read = 1,
    Write = 2,
}

/// `FileAccess` 边界接缝：供纯 `std` 真值对拍与 `gdext` 控制器共用。
pub trait CampaignFileAccess {
    /// 对应 `FileAccess::open(path, mode)`，返回是否成功拿到句柄。
    fn open(&mut self, path: &str, mode: CampaignFileMode) -> bool;
    /// 对应 `FileAccess::get_as_text()`（仅在 `open(Read)` 成功且尚未 `close` 时调用）。
    fn get_as_text(&mut self) -> String;
    /// 对应 `FileAccess::store_string(text)`（仅在 `open(Write)` 成功且尚未 `close` 时调用，**不附尾换行**）。
    fn store_string(&mut self, text: &str);
    /// 对应 `FileAccess::close()`（仅在 `open` 成功时成对调用）。
    fn close(&mut self);
}

/// 战役选关按钮树接缝：对应原版 `GraphwarNodes::get_node_by_name` + `CanvasItem::set_visible`。
pub trait CampaignLevelNodes {
    /// 查找名为 `node_name`（`level_0`..`level_20`）的按钮并调用 `CanvasItem::set_visible(visible)`。
    ///
    /// 节点不存在时返回 `None`，与原版 `GraphwarNodes::get_node_by_name -> Option<Gd<Node>>` 对齐；
    /// [`GraphwarCampaignControl::show_hide_campaign_levels`] 对返回值执行 `.unwrap()`，缺节点即 panic。
    fn set_level_visible(&mut self, node_name: &str, visible: bool) -> Option<()>;
}

/// 原版 `GraphwarCampaignControl` 控制器。
///
/// 原版在 Linux / arm64 / Windows 上均为单字段结构（`root_node: Gd<Node>`，16 字节，
/// 外层包 `Rc<RefCell<GraphwarCampaignControl>>` 挂在 `GraphwarRootNode` 下）。
/// 为保持本模块可不依赖 `godot` 独立编译，用泛型 `N` 承载 `root_node` 接缝；
/// 缺省参数 `()` 允许无泛型实参直接调用静态方法 [`Self::get_level_as_int`] 与 [`Self::get_current_level`]。
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct GraphwarCampaignControl<N = ()> {
    pub root_node: N,
}

impl GraphwarCampaignControl {
    /// 原版 `GraphwarCampaignControl::get_level_as_int`（`逐位`）。
    ///
    /// 按 `'_'` 切分后取最后一段，交由标准库 `<u32 as FromStr>::from_str` 解析：
    /// 接受前导 `+` 与前导零（如 `"level_+5"` → `Some(5)`），拒绝尾部空白/换行
    /// （如 `"level_20\n"` → `None`）及 `u32` 溢出；解析失败返回 `None`（不 panic）。
    pub fn get_level_as_int(level_name: &str) -> Option<u32> {
        level_name.split('_').next_back()?.parse::<u32>().ok()
    }

    /// 原版 `GraphwarCampaignControl::get_current_level`（`逐位`）。
    ///
    /// 以 `READ(1)` 打开 `user://campaign.save`：打开失败直接返回 `None`（不调用 `close`）；
    /// 成功则 `get_as_text()` → `get_level_as_int` → `close()` 并返回 `Option<u32>`。
    pub fn get_current_level(fs: &mut impl CampaignFileAccess) -> Option<u32> {
        if !fs.open(CAMPAIGN_SAVE_PATH, CampaignFileMode::Read) {
            return None;
        }
        let text = fs.get_as_text();
        let level = Self::get_level_as_int(&text);
        fs.close();
        level
    }
}

impl<N> GraphwarCampaignControl<N> {
    /// 构造绑定 `root_node` 接缝的 `GraphwarCampaignControl`。
    pub const fn new(root_node: N) -> Self {
        Self { root_node }
    }
}

impl<N: CampaignLevelNodes> GraphwarCampaignControl<N> {
    /// 原版 `GraphwarCampaignControl::load_current_level`（`逐位`）。
    ///
    /// Windows 为独立导出函数，Linux / arm64 内联于 `GraphwarRootNode::ready`：
    /// 调用 `get_current_level()`，命中 `Some(n)` 则以 `n.wrapping_add(1)`、
    /// 否则以 `0` 调用 [`Self::show_hide_campaign_levels`]。
    pub fn load_current_level(&mut self, fs: &mut impl CampaignFileAccess) {
        let max_visible = GraphwarCampaignControl::get_current_level(fs)
            .map(|n| n.wrapping_add(1))
            .unwrap_or(0);
        self.show_hide_campaign_levels(max_visible);
    }

    /// 原版 `GraphwarCampaignControl::save_current_level`（`逐位`）。
    ///
    /// 完整机器码流程：
    /// 1. `open("user://campaign.save", Read)`：成功则 `get_as_text()` + `close()`；
    /// 2. 若旧文本存在，分别解析 `level_name` 与旧文本：
    ///    - `(Some(n), Some(o))` 且 `n <= o` → 立即返回；
    ///    - `(None, Some(_))` → 立即返回（不用无效串覆盖有效存档）；
    ///    - `(Some(n), Some(o))` 且 `n > o`，或 `(_, None)` → 继续写盘；
    /// 3. `open("user://campaign.save", Write)`：成功则按原样 `store_string(level_name)`
    ///    （**无尾换行**）并 `close()`；
    /// 4. **无论第 3 步写打开是否成功**，再次调用 `get_level_as_int(level_name)`：
    ///    命中 `Some(n)` 即调用 `show_hide_campaign_levels(n.wrapping_add(1))`。
    pub fn save_current_level(&mut self, level_name: &str, fs: &mut impl CampaignFileAccess) {
        let existing = if fs.open(CAMPAIGN_SAVE_PATH, CampaignFileMode::Read) {
            let text = fs.get_as_text();
            fs.close();
            Some(text)
        } else {
            None
        };

        if let Some(existing_text) = existing {
            let new_level = GraphwarCampaignControl::get_level_as_int(level_name);
            let old_level = GraphwarCampaignControl::get_level_as_int(&existing_text);
            let should_skip = match (new_level, old_level) {
                (Some(n), Some(o)) => n <= o,
                (None, Some(_)) => true,
                (_, None) => false,
            };
            if should_skip {
                return;
            }
        }

        if fs.open(CAMPAIGN_SAVE_PATH, CampaignFileMode::Write) {
            fs.store_string(level_name);
            fs.close();
        }

        if let Some(level) = GraphwarCampaignControl::get_level_as_int(level_name) {
            self.show_hide_campaign_levels(level.wrapping_add(1));
        }
    }

    /// 原版 `GraphwarCampaignControl::show_hide_campaign_levels`（`逐位`）。
    ///
    /// 按 `0..=20` 顺序构造 `"level_{i}"`：找到节点后仅调用
    /// `CanvasItem::set_visible(i <= max_visible_level)`（不调用 `BaseButton::set_disabled`，
    /// 也不钳位 `max_visible_level`）；节点缺失时经 `Option::unwrap()` panic。
    pub fn show_hide_campaign_levels(&mut self, max_visible_level: u32) {
        for i in 0..CAMPAIGN_LEVEL_COUNT {
            let node_name = format!("level_{i}");
            self.root_node
                .set_level_visible(&node_name, i <= max_visible_level)
                .unwrap();
        }
    }
}

// ===========================================================================
// 4. 真 Godot 宿主实现（`#[cfg(feature = "gdext-bindings")]`）
// ===========================================================================

#[cfg(feature = "gdext-bindings")]
#[allow(dead_code)]
mod godot_host {
    use godot::classes::file_access::ModeFlags;
    use godot::classes::{CanvasItem, FileAccess, Node};
    use godot::prelude::*;

    use super::{
        CampaignFileAccess, CampaignFileMode, CampaignLevelNodes, GraphwarCampaignControl,
    };

    /// 与 `GraphwarNodes::get_node_by_name_rec::<CanvasItem>` 同构的先序 DFS 查找（避免跨 crate
    /// 路径依赖，使 `#[path]` 独立集成测试在 `--features gdext-bindings` 下同样可编译）。
    fn find_canvas_item_rec(root: Gd<Node>, name: &str) -> Option<Gd<CanvasItem>> {
        let children = root.get_children();
        for child in children.iter_shared() {
            if child.get_name().to_string() == name {
                if let Ok(casted) = child.clone().try_cast::<CanvasItem>() {
                    return Some(casted);
                }
            }
            if let Some(found) = find_canvas_item_rec(child, name) {
                return Some(found);
            }
        }
        None
    }

    fn find_canvas_item(node: Gd<Node>, name: &str) -> Option<Gd<CanvasItem>> {
        if node.is_inside_tree() {
            let tree_root = node.get_tree().get_root()?.upcast::<Node>();
            find_canvas_item_rec(tree_root, name)
        } else {
            find_canvas_item_rec(node, name)
        }
    }

    /// 真实 Godot `FileAccess` 宿主：直接读写 `user://campaign.save`（无尾换行）。
    #[derive(Default)]
    pub struct GodotCampaignFileAccess {
        file: Option<Gd<FileAccess>>,
        path_override: Option<String>,
    }

    impl GodotCampaignFileAccess {
        /// 使用默认原版路径 `user://campaign.save`。
        pub fn new() -> Self {
            Self::default()
        }

        /// 仅用于隔离路径自检：覆盖目标存档路径而不触碰玩家真实存档。
        pub fn with_path(path: impl Into<String>) -> Self {
            Self {
                file: None,
                path_override: Some(path.into()),
            }
        }
    }

    impl CampaignFileAccess for GodotCampaignFileAccess {
        fn open(&mut self, path: &str, mode: CampaignFileMode) -> bool {
            let target = self.path_override.as_deref().unwrap_or(path);
            let flags = match mode {
                CampaignFileMode::Read => ModeFlags::READ,
                CampaignFileMode::Write => ModeFlags::WRITE,
            };
            self.file = FileAccess::open(&GString::from(target), flags);
            self.file.is_some()
        }

        fn get_as_text(&mut self) -> String {
            self.file
                .as_ref()
                .map(|file| file.get_as_text().to_string())
                .unwrap_or_default()
        }

        fn store_string(&mut self, text: &str) {
            if let Some(file) = self.file.as_mut() {
                file.store_string(&GString::from(text));
            }
        }

        fn close(&mut self) {
            if let Some(mut file) = self.file.take() {
                file.close();
            }
        }
    }

    /// 真实 Godot 节点宿主：按原版 `GraphwarNodes::get_node_by_name` 语义定位 `level_0..=level_20`，
    /// 仅调用 `CanvasItem::set_visible`（绝不调用 `BaseButton::set_disabled`）。
    pub struct GodotCampaignLevelNodes {
        root_node: Gd<Node>,
    }

    impl GodotCampaignLevelNodes {
        pub fn new(root_node: Gd<Node>) -> Self {
            Self { root_node }
        }
    }

    impl CampaignLevelNodes for GodotCampaignLevelNodes {
        fn set_level_visible(&mut self, node_name: &str, visible: bool) -> Option<()> {
            let mut item = find_canvas_item(self.root_node.clone(), node_name)?;
            item.set_visible(visible);
            Some(())
        }
    }

    /// 绑定真实场景根节点的 `GraphwarCampaignControl` 实例（挂在 `GraphwarRootNode` 下）。
    pub type LiveCampaignControl = GraphwarCampaignControl<GodotCampaignLevelNodes>;

    impl LiveCampaignControl {
        /// 使用真实场景根节点构造活体战役控制器。
        pub fn new_live(root_node: Gd<Node>) -> Self {
            Self::new(GodotCampaignLevelNodes::new(root_node))
        }

        /// 读取默认 `user://campaign.save` 并刷新 21 个关卡按钮的 `CanvasItem::set_visible`。
        pub fn load_current_level_from_disk(&mut self) {
            let mut fs = GodotCampaignFileAccess::new();
            self.load_current_level(&mut fs);
        }

        /// 单调保存通关记录至 `user://campaign.save`（无尾换行）并刷新 21 个关卡按钮可见性。
        pub fn save_current_level_to_disk(&mut self, level_name: &str) {
            let mut fs = GodotCampaignFileAccess::new();
            self.save_current_level(level_name, &mut fs);
        }

        /// 从默认 `user://campaign.save` 读取当前已通关最高关下标（不存在或解析失败返回 `None`）。
        pub fn get_current_level_from_disk() -> Option<u32> {
            let mut fs = GodotCampaignFileAccess::new();
            GraphwarCampaignControl::get_current_level(&mut fs)
        }
    }
}

#[cfg(feature = "gdext-bindings")]
#[allow(unused_imports)]
pub use godot_host::{GodotCampaignFileAccess, GodotCampaignLevelNodes, LiveCampaignControl};
