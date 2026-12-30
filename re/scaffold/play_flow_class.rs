//! **不是原版的东西**：把播放屏的**流程权威**挂成 GDExtension 类（本文件是外壳，不是复原物）。
//!
//! # 为什么会有这一份
//!
//! `dispatch/54` 的边界：**Rust 负责状态与流程，GDScript 只负责摆节点与画。**
//! 在它之前，播放屏的两块流程是**GDScript 里的一份重复实现**：
//!
//! | 原来的 GDScript | 行数 | 它复刻的真值 | 本轮的落点 |
//! |---|---|---|---|
//! | `client/src/game/level_rules.gd`（`GwLevelRules`） | 219 | `0x473520` + `0x4759f0` + `0x478133`–`0x478236` | [`GwLevelRules`]（本文件）→ [`crate::_scaffold::offline_game_rules::LevelRules`] |
//! | `client/src/game/turn_driver.gd`（`GwTurnDriver`） | 121 | `0x463da0`（`TurnManager::next_turn`） | [`GwTurnDriver`]（本文件）→ [`crate::graphwar_turn_manager`] |
//!
//! 第三块（T31 本轮）不是"某份 `.gd` 的替身"，而是**本屏从来就没有过的那个东西**：
//! 原版的**对局状态机**（8 个 `GameState`，`[self+0x120]` 那一个字节）。播放屏在此之前
//! 只有一列 `_shot_in_flight` 布尔当投影 ⇒ [`GwTurnState`]（本文件）→ [`crate::_scaffold::turnstate::next_state`]。
//!
//! 两个类名**保持不变**（`GwLevelRules` / `GwTurnDriver`），所以播放屏的调用点只需从
//! "`.gd` 里的实现"换成"扩展类的同名方法"，不需要重命名任何概念。
//!
//! # 这里没有第二份算法
//!
//! | 方法 | 落到的纯逻辑 | 那份逻辑的档位 |
//! |---|---|---|
//! | `GwLevelRules.evaluate()` | [`crate::_scaffold::offline_game_rules::LevelRules::evaluate`] → `turnstate::winner_byte` | **逐位**（`0x478133`–`0x478236`）+ **逐位**（`0x475a64`/`0x475a80`/`0x475a88`） |
//! | `GwTurnDriver.next_shooter()` | [`crate::_scaffold::turn_probe::PlayerTurns::next_shooter`] | **逐位**（`0x463f40`–`0x463f58` 先自增再取；`0x463fc7` 最多试 len 次；`0x463fb6` 判活；`0x464016` 全灭哨兵 0） |
//! | `GwTurnDriver.round_*()` | [`crate::_scaffold::turn_probe::RoundCollection`] | **观测**（`docs/141` §4：130/130 批按公告顺序） |
//! | `GwTurnDriver` 的**玩家之间**轮转 | 本文件的 `cursor` | **未知**（原版是 `HashMap` 迭代序，`docs/109` §6-A）；这里固定成调用方给的玩家顺序 |
//! | `GwShotFlow.judge()` | [`crate::_scaffold::shot_settle::resolve_points_owned`] | **逐位**（规则本体；射手按 id 排除 = `0x3c4452`/`0x3c3e81`） |
//! | `GwLevelRules.evaluate_soldiers()` | [`crate::_scaffold::offline_match::Match::get_alive_teams`] 的入参整形 + 同一个 `evaluate` | **逐位**（`0x473520`：枚举生命表 → `0x454950` 判活 → `0x3c2120` 查队伍；只数"有没有"） |
//! | `GwTurnState.apply()` / `can_fire()` | [`crate::_scaffold::turnstate::next_state`] / `GameState::index` | 状态字节 **逐位**（变体表 `.data.rel.ro 0x9586d0`、`set_state` `0x4780cc`、`cmp BYTE [self+0x120],2` `0x470989`）；迁移序列 **观测**（真报文 `GameStateInfo`） |
//!
//! # 一处必须说明的编号换算
//!
//! 原版 `soldier_id` 是实体 id，**`0` 是"全灭"哨兵**（`0x464016` 的 `movl $0x0`），
//! 所以 `PlayerTurns` 拒绝 `0` 入表（`assert_ne!`）。界面侧用的是**士兵下标**（从 0 起），
//! 所以本类在**进出各换一次**：内部 id = 下标 + 1，返回时 −1。
//! 进 GDScript 后**不会**出现 0 号哨兵 —— 全灭/无表一律 `-1`（与删掉的 `.gd` 同一约定）。

use godot::classes::RefCounted;
use godot::prelude::*;

use std::cell::RefCell;
use std::rc::Rc;

use crate::_scaffold::offline_game_rules::{
    LevelKind, LevelRules, MatchState, PlannedKill, ShotEvent, ShotLifecycle, Verdict, TARGET_TEAM,
};
use crate::_scaffold::root_wiring::{
    install_kernel_bus, kernel_bus, ClientConnection, Wired, DEMO_LOCAL_PROFILE,
};
use crate::function_history_recorder::FunctionHistoryRecorder;
use crate::graphwar_color_manager::GraphwarColorManager;
use crate::graphwar_computer_player_manager::ComputerPlayers;
use crate::graphwar_effect_manager::GraphwarEffectManager;
use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use crate::graphwar_function_manager::GraphwarFunctionManager;
use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
use crate::graphwar_life_manager::LifeState;
use crate::graphwar_local_player_manager::{GraphwarLocalPlayerManager, LocalPlayerProfile};
use crate::graphwar_mode_manager::GraphwarModeManager;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_name_manager::GraphwarNameManager;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_rank_manager::GraphwarRankManager;
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::TeamTable;
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::_scaffold::turnstate::{TurnAction, TurnClock};
use crate::graphwar_play_screen_control::BotTurn;
use crate::_scaffold::shot_settle::{resolve_points_owned, Target};
use crate::_scaffold::turn_probe::{PlayerTurns, RoundCollection, SubmitResult, SOLDIER_ID_NONE};
use crate::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};
use crate::_scaffold::turnstate::{GameState, TurnEvent};

/// 士兵下标 → `PlayerTurns` 内部 id 的偏移（见文件头"编号换算"）。
const SOLDIER_ID_SHIFT: i64 = 1;

/// 靶子 id 在 `Target` 表里的上偏移（区分"士兵下标"与"靶子 id"）。
///
/// 数值与 `client/src/screens/play_screen.gd` 的 `TARGET_ID_BASE` **同值**（1000），
/// 但两处用途不同：界面上它给**实体 id** 编不撞的号；这里只用来把
/// [`crate::_scaffold::shot_settle::Target`] 的一张表切成两类。
/// 它是我方的映射约定，**不是**原版常量。
const TARGET_ID_BASE: i64 = 1000;

/// 从 `Variant` 读一个整数（缺键/类型不对 ⇒ 默认值）。GDScript 的 `int(d.get(k, def))`。
fn dict_int(d: &VarDictionary, key: &str, default: i64) -> i64 {
    d.get(key).map(|v| v.to::<i64>()).unwrap_or(default)
}

/// 从 `Variant` 读一个整数，键也是整数（GDScript 的 `{0: n, 1: m}`）。
fn dict_int_key(d: &VarDictionary, key: i64, default: i64) -> i64 {
    d.get(key).map(|v| v.to::<i64>()).unwrap_or(default)
}

/// `alive` 数组里第 `index` 位是不是 `true`（越界/非 bool ⇒ `false`）。
fn alive_at(alive: &VarArray, index: i64) -> bool {
    if index < 0 {
        return false;
    }
    match alive.get(index as usize) {
        Some(v) => v.to::<bool>(),
        None => false,
    }
}

/// 把 `Variant` 数组读成 `Vec<i64>`（缺项/类型不对的项**跳过**，与旧 `.gd` 的
/// `for x in arr: ids.append(int(x))` 在"元素都是 int"的正常输入下等价）。
fn ids_of(arr: &VarArray) -> Vec<i64> {
    let mut out = Vec::with_capacity(arr.len());
    for i in 0..arr.len() {
        if let Some(v) = arr.get(i) {
            out.push(v.to::<i64>());
        }
    }
    out
}

/// 把 `Vec<i64>` 塞进 `Variant` 数组（GDScript 侧看到的是 `Array`）。
fn int_array(xs: &[i64]) -> VarArray {
    let mut arr = VarArray::new();
    for x in xs {
        arr.push(*x);
    }
    arr
}

// ---------------------------------------------------------------------------
// GwLevelRules —— 关卡规则 + 胜负判定（`client/src/game/level_rules.gd` 的替身）
// ---------------------------------------------------------------------------

/// 一局的规则与判定（原 GDScript 类 `GwLevelRules`，现已由 Rust 持有）。
///
/// 用法与旧 `.gd` 一一对应：
///
/// ```text
/// var r := GwLevelRules.new()
/// r.from_campaign(GwCampaign.level(i), human_team)     # 旧：GwLevelRules.for_campaign(level, human_team)
/// r.from_versus(human_team)                            # 旧：GwLevelRules.for_versus(human_team)
/// r.from_match(has_targets, has_opponent, limit, team) # 旧：GwLevelRules.for_match(...)
/// r.kind_name() / r.turn_limit() / r.targets_planned() / r.level_index()
/// r.evaluate({...}) -> {over, human_won, winner_team, reason}
/// r.snapshot() -> {kind, human_team, turn_limit, level_index, targets_planned}
/// ```
///
/// ⚠️ 旧 `.gd` 的 `turn_limit` / `targets_planned` / `level_index` 是**字段**，这里是
/// **方法**（GDExtension 侧的属性要写 getter，本轮直接改成方法，调用点少 3 处）。
#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwLevelRules {
    base: Base<RefCounted>,
    rules: LevelRules,
}

#[godot_api]
impl IRefCounted for GwLevelRules {
    fn init(base: Base<RefCounted>) -> Self {
        Self { base, rules: LevelRules::for_versus(0) }
    }
}

#[godot_api]
impl GwLevelRules {
    /// 战役关：`level` 是 `GwCampaign.level(i)` 的那张表（键 `targets` / `turn_limit` /
    /// `bot_tier` / `index`，与旧 `.gd` 读的是同一批键）。
    #[func]
    fn from_campaign(&mut self, level: VarDictionary, human_team: i64) {
        let targets = dict_int(&level, "targets", 0);
        let turn_limit = dict_int(&level, "turn_limit", 0);
        let bot_tier = dict_int(&level, "bot_tier", -1);
        let index = dict_int(&level, "index", -1);
        self.rules =
            LevelRules::for_campaign(targets, bot_tier >= 0, turn_limit, index, human_team);
    }

    /// 非战役对局（LAN / 回放）：没有靶子、没有回合上限。
    #[func]
    fn from_versus(&mut self, human_team: i64) {
        self.rules = LevelRules::for_versus(human_team);
    }

    /// 通用构造（类型由"有没有靶子 / 有没有对手"决定，**只是标签**）。
    #[func]
    fn from_match(
        &mut self,
        has_targets: bool,
        has_opponent: bool,
        turn_limit: i64,
        human_team: i64,
    ) {
        self.rules = LevelRules::for_match(has_targets, has_opponent, turn_limit, human_team);
    }

    #[func]
    fn kind_name(&self) -> GString {
        GString::from(self.rules.kind_name())
    }

    #[func]
    fn turn_limit(&self) -> i64 {
        self.rules.turn_limit
    }

    #[func]
    fn targets_planned(&self) -> i64 {
        self.rules.targets_planned
    }

    #[func]
    fn level_index(&self) -> i64 {
        self.rules.level_index
    }

    #[func]
    fn human_team(&self) -> i64 {
        self.rules.human_team
    }

    #[func]
    fn has_targets(&self) -> bool {
        self.rules.has_targets()
    }

    #[func]
    fn has_opponent_rule(&self) -> bool {
        self.rules.has_opponent_rule()
    }

    /// 判一局的胜负。入参形状与旧 `.gd` 的 `evaluate(state)` **完全一致**：
    ///
    /// ```text
    /// {alive_by_team: {0: n, 1: m}, teams_present: [0, 1],
    ///  targets_total: t, targets_alive: a, turns_used: u}
    /// ```
    ///
    /// 返回 `{over, human_won, winner_team, reason}`（键名与旧 `.gd` 一致，`reason` 是
    /// 状态行/自检的标签，不参与分支）。
    #[func]
    fn evaluate(&self, state: VarDictionary) -> VarDictionary {
        // ⚠️ 这两个键是**整数** `0` / `1`（`{0: n, 1: m}`），不是字符串 —— 用 `0i64` 取。
        let alive = state.get("alive_by_team").map(|v| v.to::<VarDictionary>());
        let (alive_team0, alive_team1) = match &alive {
            Some(d) => (dict_int_key(d, 0, 0), dict_int_key(d, 1, 0)),
            None => (0, 0),
        };
        let teams_present: Vec<i64> = match state.get("teams_present") {
            Some(v) => {
                let arr = v.to::<VarArray>();
                (0..arr.len())
                    .filter_map(|i| arr.get(i))
                    .map(|v| v.to::<i64>())
                    .collect()
            }
            None => Vec::new(),
        };
        let st = MatchState {
            alive_team0,
            alive_team1,
            teams_present,
            targets_total: dict_int(&state, "targets_total", 0),
            targets_alive: dict_int(&state, "targets_alive", 0),
            turns_used: dict_int(&state, "turns_used", 0),
        };
        self.evaluate_state(&st)
    }

    /// 与 [`GwLevelRules::evaluate`] 同一个判据，但**入参是实体表**而不是已经数好的两队人数。
    ///
    /// 这一步原来在 `.gd` 的 `_alive_by_team()` + `_teams_present()` 里：两个纯循环，
    /// 一个数"每队几个活的"、一个取"开局就有士兵的队伍"。它们的原版对应物是
    /// **`get_alive_teams`（`0x473520`，640 字节，逐位）**：遍历**生命表**的 id →
    /// `0x454950` 判活 → `0x3c2120` 查队伍，返回 `(Team1 有活体, Team2 有活体)` 两位。
    /// 注意原版**只数"有没有"，不数"几个"**（`docs/150` §2.1）—— 所以这里的计数只是
    /// 中间量，判据仍然只问 `> 0` / `== 0`（[`MatchState::survivors_of`]）。
    ///
    /// `soldiers` = `_soldiers` 原表：`[{team: int, alive: bool}, …]`。**开局在场的队伍**
    /// 来自全表（含已阵亡的），否则一队全灭后 `enemy_present` 永远为假、对战关判不出胜负。
    #[func]
    fn evaluate_soldiers(
        &self,
        soldiers: VarArray,
        targets_total: i64,
        targets_alive: i64,
        turns_used: i64,
    ) -> VarDictionary {
        let mut alive_team0 = 0i64;
        let mut alive_team1 = 0i64;
        let mut teams_present: Vec<i64> = Vec::new();
        for i in 0..soldiers.len() {
            let Some(v) = soldiers.get(i) else { continue };
            let d = v.to::<VarDictionary>();
            let team = dict_int(&d, "team", 0);
            if !teams_present.contains(&team) {
                teams_present.push(team);
            }
            if !d.get("alive").map(|v| v.to::<bool>()).unwrap_or(false) {
                continue;
            }
            match team {
                0 => alive_team0 += 1,
                1 => alive_team1 += 1,
                _ => {} // 其它队伍号不进 `MatchState` 的两个计数位（与原 `.gd` 同形）
            }
        }
        let st = MatchState {
            alive_team0,
            alive_team1,
            teams_present,
            targets_total,
            targets_alive,
            turns_used,
        };
        self.evaluate_state(&st)
    }

    /// `MatchState` → GDScript 字典（两个入口共用这一份整形，键与旧 `.gd` 一致）。
    fn evaluate_state(&self, st: &MatchState) -> VarDictionary {
        let v = self.rules.evaluate(st);
        let mut out = VarDictionary::new();
        out.set("over", v.over);
        out.set("human_won", v.human_won);
        out.set("winner_team", v.winner_team);
        out.set("reason", &GString::from(v.reason));
        out.set("verdict_byte", verdict_byte(&v));
        out
    }

    /// 诊断快照（状态行与自检用），键与旧 `.gd` 的 `snapshot()` 一致。
    #[func]
    fn snapshot(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        d.set("kind", &GString::from(self.rules.kind_name()));
        d.set("human_team", self.rules.human_team);
        d.set("turn_limit", self.rules.turn_limit);
        d.set("level_index", self.rules.level_index);
        d.set("targets_planned", self.rules.targets_planned);
        d.set("has_targets", self.rules.has_targets());
        d.set("has_opponent_rule", self.rules.has_opponent_rule());
        d.set("target_team", TARGET_TEAM);
        d.set("kind_is_both", self.rules.kind == LevelKind::Both);
        d
    }

    /// 靶子所在的队伍号（`docs/150` §Q1：恒为 1 = Team2）。给界面归队用。
    #[func]
    fn target_team(&self) -> i64 {
        TARGET_TEAM
    }
}

/// 真值 `[self+0x11f]` 那个胜方字节，**给自检对拍用**（`0`=Team1、`1`=Team2、`2`=没人）。
///
/// 它是从 [`crate::_scaffold::turnstate::winner_byte`] 的同一张表来的（`0x478133`–`0x478236`），
/// 但 [`crate::graphwar_play_screen_control::Verdict`] 只保留界面要的四项，所以这里
/// 再算一次给诊断/断言看 —— **不是**第二条判定路径。
fn verdict_byte(v: &Verdict) -> i64 {
    match (v.over, v.human_won, v.reason) {
        (false, ..) => -1,
        // 界面四项 + reason 足以还原这张表：没人赢的两种收场 reason 都是它。
        (true, _, "mutual_wipe") => 2,
        (true, true, _) => 0,  // 人类赢 ⇒ 人类那队是唯一还有活实体的一队
        (true, false, "turn_limit") => 1,
        (true, false, _) => 1,
    }
}

// ---------------------------------------------------------------------------
// 联机局的那一台 `GraphwarTurnManager`（T117 / `docs/06-verification.md` (6-161)）
// ---------------------------------------------------------------------------
//
// # 原版这一台归谁管（判据链见 `docs/06-verification.md` (6-161.2)、预注册 `fixtures/client_flow2_plan.txt` P1-*）
//
// **不归播放屏管。** 它由 `GraphwarGameClient::new`（x86 **`0x517690`**）在"这台客户端被创建"
// 时注册进模块容器：
//
// ```text
// 0x517812  alloc 0x48                      ; Rc<RefCell<GraphwarModuleContainer>>（16+8+48 = 72）
// 0x517cbe  call 0x463790                   ; GraphwarTurnManager::new（体内只有 2 条 subscribe）
// 0x517cc9  call 0x46a030                   ; ModuleContainer::add_module::<GraphwarTurnManager>
// 0x517f1d  mov  [r12+0x40], r15            ; 容器 Rc 存进 GameClient+0x40
// ```
//
// `GraphwarGameClient::new` 的三个调用者全是 `GraphwarBackend::start_client_to_*`
// （`0x514f20` 回放 / `0x515590` 本地服 / `0x5159a0` 远端服，经 GOT 槽 `0x9bc458`）
// ⇒ **一台客户端一局**，容器里那一台 `TurnManager` 的生命周期就是这一局。
//
// `set_turn` 的宿主也正是"容器里的那一台"：`GraphwarRemoteEventHandler::handle_server_remote_event`
// （x86 `0x3e2830`）的 `TurnInfo` 臂
//
// ```text
// 0x3e313b  call 0x46ce20    ; get_module_wk::<GraphwarTurnManager>（None 就什么都不做）
// 0x3e3164  mov  rdi, r15 / add rdi, 0x18   ; &RefCell 载荷 = &GraphwarTurnManager
// 0x3e3170  call 0x4638f0    ; set_turn(player_id, soldier_id)
// ```
//
// # 我方缺的到底是什么
//
// `dispatch`（`src/graphwar_remote_event_handler.rs`，T49 搬过去的）**早就**在 `TurnInfo` 上调
// `w.turn_manager().borrow_mut().set_turn(...)` ⇒ 写路径是通的。缺的是**实例的生命周期**：
// 我方容器是进程级单例（[`install_kernel_bus`]），装配时还灌了 2 个**演示玩家**
// （`root_wiring.rs` 装配段 ⑬，`DEMO_PLAYERS` = 玩家 1 的士兵 `[1,2]` / 玩家 2 的士兵 `[3]`），
// 而且跨局复用（`ensure_installed` 幂等）⇒ 线上 `TurnInfo` 写的是"演示 + 上一局"的那一台。
//
// 实测（改前，`--headless --script`，探针脚本见 `docs/06-verification.md` (6-161.4)）：`TurnModeInfo=SimultaneousTurns`
// + `TurnInfo{229,230}` 之后 `get_current_turn_players()` = **`[1, 2, 229]`** ——
// 同时回合支（`0x4627e9`–`0x462844`，返回玩家表**全部键**）把演示玩家 1/2 泄漏出来了。
//
// 本轮补的就是这一件事：**每局开始时把那一台换成一间空表**（重做 `0x517cbe` + `0x517cc9` 两步）。

/// 联机局 `TurnManager` 的**注册台账**（本类自己记的诊断值，原版没有这个结构）。
#[derive(Debug, Clone, Default)]
struct OnlineTurn {
    /// 已注册过几局（[`GwTurnDriver::online_begin_match`] 的调用序号；`0` = 还没注册过）。
    match_id: i64,
    /// 注册那一刻从**旧**实例读到的回合模式（结转进新实例，见 `online_begin_match` 文档）。
    carried_mode: TurnMode,
    /// 注册那一刻旧实例的"当前回合玩家表"条数（演示数据/上一局残留的量化，诊断用）。
    replaced_players: i64,
    /// 最近一次注册的自检结果（`false` ⇒ [`OnlineTurn::error`] 说为什么）。
    ok: bool,
    error: String,
    /// 同一时刻**其它 21 个模块**的每局重建台账（T120，见 [`OnlineModules`]）。
    ///
    /// 原版 22 条 `add_module` 全在 `GraphwarGameClient::new` 里 ⇒ 每局都是新的；
    /// 我方容器是进程级单例 ⇒ 这一栏记"每局重建了哪些、哪些没重建、状态量怎么变的"。
    modules: OnlineModules,
}

/// 容器里那一台 `TurnManager` 的**只读快照**（纯 Rust，不碰引擎）。
///
/// 字段一一对应原版两个 getter 与两个诊断口：
/// `players` = `get_current_turn_players`（`0x4627c0`）、`soldiers` = `get_current_turn_soldiers`
/// （`0x4628d0`）、`order` = 出场序表（`TurnData[+0x8]/[+0x10]`）、`current_player` =
/// `TurnData[+0x18]` 游标指向的那一格、`mode_byte` = `TurnData[+0x58]`（`0x462c10`）。
#[derive(Debug, Clone, PartialEq, Eq)]
struct OnlineTurnSnapshot {
    players: Vec<i64>,
    soldiers: Vec<i64>,
    order: Vec<i64>,
    current_player: i64,
    mode_byte: u8,
}

/// 把容器里那一台 `TurnManager` 换成一间空表，返回 `(结转的模式, 被换掉的玩家表条数, 自检)`。
///
/// 三步严格对应原版 `GraphwarGameClient::new` 的注册段：
/// 读旧实例（只为结转 `turn_mode`）→ `TurnManager::new()`（`0x463790`，空表）→
/// `add_module::<TurnManager>`（`0x46a030` 的语义）。
///
/// 自检（写回 [`OnlineTurn::ok`]）：注册完必须**取得回来**且**两个 getter 都空**；
/// 否则说明这台实例不是"等着 `set_turn` 来填"的那种（原版 `new` 里也没有任何玩家数据）。
fn register_fresh_online_turn_manager() -> (TurnMode, i64, Result<(), String>) {
    let bus = install_kernel_bus();
    let wiring = bus.borrow().wiring().clone();
    let container = wiring.container();
    // ① 旧实例（演示装配 / 上一局）：只读模式与玩家条数，别的什么都不带过去。
    let (mode, players) = {
        let guard = container.borrow();
        match guard.get_module::<GraphwarTurnManager>() {
            Some(tm) => {
                let tm = tm.borrow();
                (tm.get_turn_mode(), tm.get_current_turn_players().len() as i64)
            }
            None => (TurnMode::default(), 0),
        }
    };
    // ② 新的空表（`GraphwarTurnManager::new` = `0x463790` 的语义：订 2 条事件、不写玩家表）。
    let fresh = wiring.fresh_turns();
    fresh.borrow().data.lock().unwrap().mode = mode;
    // ③ 注册（`0x517cc9 add_module::<GraphwarTurnManager>`）。
    container.borrow_mut().add_module(fresh);
    // ④ 自检：取得回来 + 空表。
    let check = {
        let guard = container.borrow();
        match guard.get_module::<GraphwarTurnManager>() {
            Some(tm) => {
                let tm = tm.borrow();
                let order_empty = tm.data.lock().unwrap().rotation.ids.is_empty();
                if order_empty && tm.get_current_turn_players().is_empty() {
                    Ok(())
                } else {
                    Err(String::from("注册后的实例不是空表"))
                }
            }
            None => Err(String::from("add_module 之后 get_module 取不回来")),
        }
    };
    (mode, players, check)
}

/// 读容器里那一台 `GraphwarTurnManager`（`None` = 容器没装 / 容器里没有这一型）。
fn read_online_turn_snapshot() -> Option<OnlineTurnSnapshot> {
    let bus = kernel_bus()?;
    let container = bus.borrow().wiring().container();
    let guard = container.borrow();
    let tm = guard.get_module::<GraphwarTurnManager>()?;
    let tm = tm.borrow();
    let data = tm.data.lock().unwrap();
    let players = data.get_current_turn_players().into_iter().map(i64::from).collect();
    let soldiers = data.get_current_turn_soldiers().into_iter().map(i64::from).collect();
    let order = data.rotation.ids.iter().copied().map(i64::from).collect();
    let current_player = data.rotation.ids.get(data.rotation.current).map_or(-1, |&id| i64::from(id));
    let mode_byte = data.mode.byte();
    Some(OnlineTurnSnapshot {
        players,
        soldiers,
        order,
        current_player,
        mode_byte,
    })
}

// ---------------------------------------------------------------------------
// 每局一次的**全部**模块重建（T120 / `docs/06-verification.md` (6-165)）
// ---------------------------------------------------------------------------
//
// # 原版：22 条 `add_module` 全在 `GraphwarGameClient::new`（x86 `0x517690`）里
//
// 逐条取证（`addr_probe.py dis 0x517690` + `graphwar_module_container::MODULES` 的槽表；
// 22 条 = `REGISTRATION_SITES[0].count`，本轮**复核了一遍**，且把每条前面的 `::new`
// 用 `panic::Location` 定名。`Location` 缺锚的 5 个（Function/Effect/Mode/History/Name）
// 用"注册序 + 订阅事件"交叉定名）：
//
// ```text
//   #  槽地址      模块                            ::new（注册前那一次 call）
//   1  0x469810   GraphwarTickHandler             0x517885 call 0x519690
//   2  0x469950   GraphwarClientConnectionHandler 0x5178cb call 0x4599f0
//   3  0x4694f0   GraphwarLocalPlayerManager      **内联**（3 条 subscribe 就在 new 体内）
//   4  0x469f90   GraphwarPlayerManager           0x517abc call 0x455410
//   5  0x46a170   GraphwarSoldierManager          0x517af8 call 0x455760
//   6  0x46a0d0   GraphwarPlanePosManager         0x517b27 call 0x3c6d30
//   7  0x46a210   GraphwarGameStateManager        0x517b65 call 0x477bc0
//   8  0x469db0   GraphwarFunctionManager         0x517b9f call 0x5236e0
//   9  0x46a350   GraphwarTargetManager           0x517bdb call 0x465910
//  10  0x469770   GraphwarTeamManager             0x517c17 call 0x3c1fc0
//  11  0x469b30   GraphwarLifeManager             0x517c46 call 0x454790
//  12  0x46a3f0   GraphwarObstacleManager         0x517c82 call 0x3f2360
//  13  0x46a030   GraphwarTurnManager             0x517cbe call 0x463790   ← T117 已做
//  14  0x469630   GraphwarEffectManager           0x517cfa call 0x519ba0
//  15  0x469a90   GraphwarModeManager             0x517d36 call 0x5186c0
//  16  0x4698b0   GraphwarGraphicsManager         0x517d73 call 0x469390
//  17  0x469d10   GraphwarEntityEffectManager     0x517daf call 0x478490
//  18  0x469e50   GraphwarComputerPlayerManager   0x517deb call 0x47a720
//  19  0x469bd0   FunctionHistoryRecorder         0x517e27 call 0x3f10a0
//  20  0x46a2b0   GraphwarNameManager             0x517e63 call 0x519100
//  21  0x469590   GraphwarColorManager            0x517e9f call 0x465620
//  22  0x469ef0   GraphwarRankManager             0x517edb call 0x454f30
// ```
//
// **这 22 条不是"值得怀疑"，是构造出来的**：容器 `Rc` 就在同一个函数里分配
// （`0x517812 alloc 0x48`）、最后存进 `GameClient+0x40`（`0x517f1d`），而 `new` 的调用者
// 只有 `GraphwarBackend::start_client_to_*` 三个（GOT 槽 `0x9bc458`）⇒ **一台客户端 = 一局
// = 一套新的 22 个模块**。回放那一支（`0x514f20` 的 `0x514f6f call [0x9bc458]`）也走同一条
// ⇒ **回放局同样有这 22 台**（`docs/06-verification.md` (6-165.3)）。
//
// # 我方：容器是进程级单例，装配时灌了演示数据、且跨局复用
//
// `root_wiring::assemble_demo*` 一次装 22 个（`Wired::ALL`），其中 **4 个带演示/抓包残留**：
// `PlayerManager`（2 个演示玩家）/ `SoldierManager`（3 个士兵）/ `TeamManager`（2 条队伍）/
// `TurnManager`（2 个玩家），另有 `ModeManager`（抓包手对的 3 个模式）与
// `LocalPlayerManager`（空串配置）—— 这些本来属于"这一局"的槽，跨局复用就成了残留。
//
// ⇒ 本函数做的就是原版 `new` 里那 22 步的**第 2 步**（`add_module`；第 1 步 `::new` 由各模块
// 自己的构造函数当），每局一次。**状态该不该结转**按原版时序判：原版容器**在任何事件之前**
// 就建好 ⇒ 那时到不了的数据不结转（一律清空）；握手期可能已经收到、而原版必然落在新实例上的
// 那几样（`PlanePosManager` 的事件队列 `Rc`、`ModeManager` 的 3 个模式、`TurnManager` 的
// `turn_mode`、`LocalPlayerManager` 的本机配置）**结转**。

/// 一个模块"每局重建"的读数。
#[derive(Debug, Clone, PartialEq, Eq)]
struct ModuleReset {
    /// 原版类型名（`graphwar_module_container::MODULES` 的原文）。
    name: &'static str,
    /// 重建**前**的状态量（`None` = 该模块没有可比的表长口径）。
    before: Option<i64>,
    /// 重建**后**的状态量。
    after: Option<i64>,
    /// `true` = 注册完能按类型取回（`add_module` 之后 `get_module` 成功）。
    ok: bool,
}

/// 22 个模块的每局重建台账（[`GwTurnDriver::online_begin_match`] 写、`online_modules_state` 读）。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
struct OnlineModules {
    /// 重建过的模块（按原版注册序；`TurnManager` 由 [`register_fresh_online_turn_manager`]
    /// 那一步做，此处记在同一位置以便跟原版 22 条对齐）。
    resets: Vec<ModuleReset>,
    /// **本轮不重建**的模块与理由（`"名字"` + 一句话；[`OnlineModules::verify_complete`] 钉住
    /// "重建 ∪ 不重建 = 原版 22 条"）。
    skipped: Vec<(&'static str, &'static str)>,
}

impl OnlineModules {
    /// 重建了几个、跳过几个。
    fn tallies(&self) -> (usize, usize) {
        (self.resets.len(), self.skipped.len())
    }

    /// 重建成功的个数（`ok == true`）。
    fn ok_count(&self) -> usize {
        self.resets.iter().filter(|r| r.ok).count()
    }

    /// 自检：**重建 ∪ 跳过 = 原版 `GraphwarGameClient::new` 的那 22 型**（一个不多一个不少）。
    ///
    /// 判据来源不是本文件自己写的清单，而是 `Wired::ALL`（= `graphwar_module_container::MODULES`
    /// 里被这个装配点注册的那 22 型，见 `root_wiring::Wired` 的文档与 `ROSTER` 表）。
    /// 返回 `Err(缺的/多的)` 描述。
    fn verify_complete(&self) -> Result<(), String> {
        let mut got: Vec<&'static str> = self.resets.iter().map(|r| r.name).collect();
        got.extend(self.skipped.iter().map(|(n, _)| *n));
        got.sort_unstable();
        let mut want: Vec<&'static str> = Wired::ALL.iter().map(|w| w.type_name()).collect();
        want.sort_unstable();
        if got == want {
            Ok(())
        } else {
            let missing: Vec<_> = want.iter().filter(|n| !got.contains(n)).collect();
            let extra: Vec<_> = got.iter().filter(|n| !want.contains(n)).collect();
            Err(format!("缺 {missing:?} / 多 {extra:?}"))
        }
    }
}

/// 把一条新实例注册进容器（原版 `0x517cc9 add_module::<M>` 的形状），返回能否取回。
fn rereg<M: 'static>(container: &Rc<RefCell<GraphwarModuleContainer>>, fresh: M) -> bool {
    container.borrow_mut().add_module(Rc::new(RefCell::new(fresh)));
    container.borrow().get_module::<M>().is_some()
}

/// 读容器里某一型的某个量（`None` = 容器里没有这一型）。
///
/// `FnOnce` 而不是 `Fn`：所有调用点都只读一次，且借用期必须**在**这次调用里结束
/// （不然外面再 `add_module` 会 `already borrowed`）。
fn read_of<M: 'static, T, F: FnOnce(&M) -> T>(
    container: &Rc<RefCell<GraphwarModuleContainer>>,
    f: F,
) -> Option<T> {
    let guard = container.borrow();
    let module = guard.get_module::<M>()?;
    let module = module.borrow();
    Some(f(&module))
}

/// 演示入口每局按 `GraphwarGameClient::new` 的顺序处理 22 个槽。
/// `GraphwarTurnManager` 的探针由 [`register_fresh_online_turn_manager`] 单独替换。
///
/// 顺序 = 原版注册序（`add_module` 进的是 `HashMap`，顺序本身无语义；照抄是为了可核对）。
/// 每一项都记"改前 / 改后"的状态量 —— 这就是"残留到底存不存在"的可复算读数。
fn register_fresh_online_match_modules() -> OnlineModules {
    let bus = install_kernel_bus();
    let wiring = bus.borrow().wiring().clone();
    let container = wiring.container();
    let mut out = OnlineModules::default();

    // ---- ① GraphwarTickHandler（`new` 0x519690：只订 connected_to_server_event）--------
    // 先换内部处理器，随后所有新订阅都绑定在本局。旧实例即使被观察口持有也收不到新事件。
    {
        let count = |m: &GraphwarTickHandler| i64::from(m.current_tick);
        let before = read_of::<GraphwarTickHandler, _, _>(&container, count);
        container.borrow_mut().add_module(wiring.fresh_tick());
        let after = read_of::<GraphwarTickHandler, _, _>(&container, count);
        out.resets.push(ModuleReset {
            name: "GraphwarTickHandler",
            before,
            after,
            ok: after == Some(0),
        });
    }

    // ② 连接槽保持离线。网络会话由独立的 GraphwarGameClient 持有。
    {
        let count = |m: &ClientConnection| i64::from(m.connection_id.unwrap_or_default());
        let before = read_of::<ClientConnection, _, _>(&container, count);
        container.borrow_mut().add_module(wiring.fresh_connection());
        let after = read_of::<ClientConnection, _, _>(&container, count);
        out.resets.push(ModuleReset {
            name: "GraphwarClientConnectionHandler",
            before,
            after,
            ok: after == Some(0),
        });
    }

    // ---- ③ GraphwarLocalPlayerManager（`new` 内联在 0x517690 体内，3 条 subscribe）-----
    // 重置玩家列表和可选连接号，保留本机配置。
    {
        let before = read_of::<GraphwarLocalPlayerManager, _, _>(&container, |m| {
            m.player_ids.len() as i64
        });
        let profile: LocalPlayerProfile =
            read_of::<GraphwarLocalPlayerManager, _, _>(&container, |m| m.local_profile())
                .unwrap_or_else(|| DEMO_LOCAL_PROFILE.clone());
        let ok = rereg(&container, GraphwarLocalPlayerManager::standalone(profile));
        let after = read_of::<GraphwarLocalPlayerManager, _, _>(&container, |m| {
            m.player_ids.len() as i64
        });
        out.resets.push(ModuleReset { name: "GraphwarLocalPlayerManager", before, after, ok });
    }

    // ---- ④ GraphwarPlayerManager（`new` 0x455410）---------------------------------------
    // `player_id → connection_id`。演示装配灌了 2 个演示玩家 ⇒ 这是最直接的残留。
    {
        let before = read_of::<GraphwarPlayerManager, _, _>(&container, |m| m.len() as i64);
        let ok = rereg(&container, GraphwarPlayerManager::default());
        let after = read_of::<GraphwarPlayerManager, _, _>(&container, |m| m.len() as i64);
        out.resets.push(ModuleReset { name: "GraphwarPlayerManager", before, after, ok });
    }

    // ---- ⑤ GraphwarSoldierManager（`new` 0x455760）--------------------------------------
    {
        let before = read_of::<SoldierTable, _, _>(&container, |m| m.len() as i64);
        let ok = rereg(&container, SoldierTable::default());
        let after = read_of::<SoldierTable, _, _>(&container, |m| m.len() as i64);
        out.resets.push(ModuleReset { name: "GraphwarSoldierManager", before, after, ok });
    }

    // ---- ⑥ GraphwarPlanePosManager（`new` 0x3c6d30：`Rc::new_cyclic` + 2 条 subscribe）--
    // 状态 = 位置表（`Arc<Mutex<…>>` 里）。`+0x08` 那条事件队列 `Rc` 是**通道**、不是本局
    // 数据（原版由 `GameClient` 持有并共享给所有 manager）⇒ **结转**。
    {
        let count = |m: &GraphwarPlanePosManager| m.data.lock().map(|d| d.positions.len() as i64).unwrap_or(-1);
        let before = read_of::<GraphwarPlanePosManager, _, _>(&container, count);
        container.borrow_mut().add_module(wiring.fresh_plane_pos(bus.borrow().queue()));
        let after = read_of::<GraphwarPlanePosManager, _, _>(&container, count);
        out.resets.push(ModuleReset {
            name: "GraphwarPlanePosManager",
            before,
            after,
            ok: after == Some(0),
        });
    }

    {
        use crate::_scaffold::offline_match::GraphwarGameStateManager;
        let count = |g: &GraphwarGameStateManager| i64::from(g.turn_count);
        let before = read_of::<GraphwarGameStateManager, _, _>(&container, count);
        let fresh = wiring.fresh_game_state();
        container.borrow_mut().add_module(fresh);
        let after = read_of::<GraphwarGameStateManager, _, _>(&container, count);
        out.resets.push(ModuleReset {
            name: "GraphwarGameStateManager",
            before,
            after,
            ok: after == Some(0),
        });
    }

    // ---- ⑧ GraphwarFunctionManager（`new` 0x5236e0：**0 条 subscribe**，正面证据）-------
    {
        let count = |m: &GraphwarFunctionManager| m.all_owner_ids().len() as i64;
        let before = read_of::<GraphwarFunctionManager, _, _>(&container, count);
        container.borrow_mut().add_module(wiring.fresh_functions());
        let after = read_of::<GraphwarFunctionManager, _, _>(&container, count);
        out.resets.push(ModuleReset {
            name: "GraphwarFunctionManager",
            before,
            after,
            ok: after == Some(0),
        });
    }

    // ---- ⑨ GraphwarTargetManager（`new` 0x465910）---------------------------------------
    {
        let before = read_of::<GraphwarTargetManager, _, _>(&container, |m| m.len() as i64);
        let ok = rereg(&container, GraphwarTargetManager::default());
        let after = read_of::<GraphwarTargetManager, _, _>(&container, |m| m.len() as i64);
        out.resets.push(ModuleReset { name: "GraphwarTargetManager", before, after, ok });
    }

    // ---- ⑩ GraphwarTeamManager（`new` 0x3c1fc0）-----------------------------------------
    {
        let before = read_of::<TeamTable, _, _>(&container, |m| m.len() as i64);
        let ok = rereg(&container, TeamTable::default());
        let after = read_of::<TeamTable, _, _>(&container, |m| m.len() as i64);
        out.resets.push(ModuleReset { name: "GraphwarTeamManager", before, after, ok });
    }

    // ---- ⑪ GraphwarLifeManager（`new` 0x454790：两张表 + 3 条 subscribe）----------------
    {
        let before = read_of::<LifeState, _, _>(&container, |m| {
            let (a, q) = m.lens();
            (a + q) as i64
        });
        let ok = rereg(&container, LifeState::default());
        let after = read_of::<LifeState, _, _>(&container, |m| {
            let (a, q) = m.lens();
            (a + q) as i64
        });
        out.resets.push(ModuleReset { name: "GraphwarLifeManager", before, after, ok });
    }

    // ---- ⑫ GraphwarObstacleManager（`new` 0x3f2360：600000 B 网格 + 1 条 subscribe）-----
    // 记录待销毁桶数。网格清空另由坐标读取验证。
    {
        let count = |m: &GraphwarObstacleManager| m.pending_destroy.len() as i64;
        let before = read_of::<GraphwarObstacleManager, _, _>(&container, count);
        container.borrow_mut().add_module(wiring.fresh_obstacles());
        let after = read_of::<GraphwarObstacleManager, _, _>(&container, count);
        out.resets.push(ModuleReset {
            name: "GraphwarObstacleManager",
            before,
            after,
            ok: after == Some(0),
        });
    }

    // ---- ⑬ GraphwarTurnManager —— 由 register_fresh_online_turn_manager() 做（T117）----
    // 这里**只记一行**，让台账与原版 22 条对齐；读数由那一支填（见 online_modules_state）。
    out.resets.push(ModuleReset {
        name: "GraphwarTurnManager",
        before: None,
        after: None,
        ok: true,
    });

    // ---- ⑭ GraphwarEffectManager（`new` 0x519ba0：1 条 subscribe tick_event）------------
    {
        let before = read_of::<GraphwarEffectManager, _, _>(&container, |m| m.len() as i64);
        container.borrow_mut().add_module(wiring.fresh_effects());
        let after = read_of::<GraphwarEffectManager, _, _>(&container, |m| m.len() as i64);
        out.resets.push(ModuleReset { name: "GraphwarEffectManager", before, after, ok: after == Some(0) });
    }

    // ---- ⑮ GraphwarModeManager（`new` 0x5186c0：1 条 subscribe new_connection_event）----
    // 三个模式由 `AxisModeInfo` / `FunctionModeInfo` / `TimeModeInfo` 驱动，我方的
    // `_begin_online` 落在握手之后 ⇒ 已经收到的三值**结转**（与原版"容器先建、事件后到"
    // 的时序等价，同一套理由见 T117 结转 `turn_mode`）。
    {
        let carried = read_of::<GraphwarModeManager, _, _>(&container, |m| {
            (m.axis_mode, m.function_mode, m.time_mode)
        });
        let (axis, function, time) = carried.unwrap_or_default();
        let ok = rereg(&container, GraphwarModeManager::with_modes(axis, function, time));
        out.resets.push(ModuleReset { name: "GraphwarModeManager", before: None, after: None, ok });
    }

    // ---- ⑯ GraphwarGraphicsManager（`new` 0x469390：3 张表 + 2 条 subscribe）------------
    {
        let before = read_of::<GraphwarGraphicsManager, _, _>(&container, |m| {
            (m.skins.len() + m.faces.len() + m.hats.len()) as i64
        });
        let ok = rereg(&container, GraphwarGraphicsManager::default());
        let after = read_of::<GraphwarGraphicsManager, _, _>(&container, |m| {
            (m.skins.len() + m.faces.len() + m.hats.len()) as i64
        });
        out.resets.push(ModuleReset { name: "GraphwarGraphicsManager", before, after, ok });
    }

    // ---- ⑰ GraphwarEntityEffectManager（`new` 0x478490）---------------------------------
    {
        let before = read_of::<GraphwarEntityEffectManager, _, _>(&container, |m| m.len() as i64);
        let ok = rereg(&container, GraphwarEntityEffectManager::default());
        let after = read_of::<GraphwarEntityEffectManager, _, _>(&container, |m| m.len() as i64);
        out.resets.push(ModuleReset { name: "GraphwarEntityEffectManager", before, after, ok });
    }

    // ---- ⑱ GraphwarComputerPlayerManager（`new` 0x47a720：3 条 subscribe）--------------
    {
        let before = read_of::<ComputerPlayers, _, _>(&container, |m| m.len() as i64);
        let ok = rereg(&container, ComputerPlayers::default());
        let after = read_of::<ComputerPlayers, _, _>(&container, |m| m.len() as i64);
        out.resets.push(ModuleReset { name: "GraphwarComputerPlayerManager", before, after, ok });
    }

    // ---- ⑲ FunctionHistoryRecorder（`new` 0x3f10a0：1 条 subscribe function_info_event）-
    // 只写不删的 `Vec<FunctionData>`：跨局复用 = 上一局的函数历史一直带着。
    {
        let count = |m: &FunctionHistoryRecorder| m.entries().len() as i64;
        let before = read_of::<FunctionHistoryRecorder, _, _>(&container, count);
        container.borrow_mut().add_module(wiring.fresh_history());
        let after = read_of::<FunctionHistoryRecorder, _, _>(&container, count);
        out.resets.push(ModuleReset {
            name: "FunctionHistoryRecorder",
            before,
            after,
            ok: after == Some(0),
        });
    }

    // ---- ⑳ GraphwarNameManager（`new` 0x519100：2 条 subscribe）-------------------------
    {
        let before = read_of::<GraphwarNameManager, _, _>(&container, |m| m.len() as i64);
        let ok = rereg(&container, GraphwarNameManager::default());
        let after = read_of::<GraphwarNameManager, _, _>(&container, |m| m.len() as i64);
        out.resets.push(ModuleReset { name: "GraphwarNameManager", before, after, ok });
    }

    // ---- ㉑ GraphwarColorManager（`new` 0x465620：两张 6 色表 + 2 条 subscribe）----------
    {
        let before = read_of::<GraphwarColorManager, _, _>(&container, |m| m.used.len() as i64);
        let ok = rereg(&container, GraphwarColorManager::default());
        let after = read_of::<GraphwarColorManager, _, _>(&container, |m| m.used.len() as i64);
        out.resets.push(ModuleReset { name: "GraphwarColorManager", before, after, ok });
    }

    // ---- ㉒ GraphwarRankManager（`new` 0x454f30：2 条 subscribe）-------------------------
    {
        let before = read_of::<GraphwarRankManager, _, _>(&container, |m| m.len() as i64);
        let ok = rereg(&container, GraphwarRankManager::default());
        let after = read_of::<GraphwarRankManager, _, _>(&container, |m| m.len() as i64);
        out.resets.push(ModuleReset { name: "GraphwarRankManager", before, after, ok });
    }

    out
}

// ---------------------------------------------------------------------------
// GwTurnDriver —— 回合射手轮转 + 同时回合收集（`client/src/game/turn_driver.gd` 的替身）
// ---------------------------------------------------------------------------

/// 回合轮转（原 GDScript 类 `GwTurnDriver`，现已由 Rust 持有）。
///
/// 用法与旧 `.gd` 一一对应（**`setup()` 的入参形状不变**，所以既有断言不用改）：
///
/// ```text
/// var td := GwTurnDriver.new()
/// td.setup([{player: 0, soldiers: [0, 1]}, ...])   # 旧：setup(groups)
/// td.setup_flat([0, 0, 1])                          # 新：按士兵下标给"谁拥有它"，省掉 GDScript 的归组循环
/// td.first_shooter(alive)   # alive: Array[bool]，按**士兵下标**下标
/// td.next_shooter(alive)    # 先自增再取；全灭/空表 ⇒ -1
/// td.current_shooter()
/// td.soldier_id_none()      # 0（`0x464016` 的哨兵；旧 `.gd` 是常量 SOLDIER_ID_NONE）
/// td.snapshot()             # {cursor, players: [{player, soldiers, index}], count}
/// td.round_open(announced)  # 同时回合制：本回合该交的玩家（公告顺序）
/// td.round_submit(player)   # {accepted, complete, waiting}
/// td.round_complete() / td.round_waiting() / td.round_reset()
/// ```
#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwTurnDriver {
    base: Base<RefCounted>,
    /// 每个玩家一张士兵表（内部 id = 下标 + [`SOLDIER_ID_SHIFT`]）。
    groups: Vec<PlayerTurns>,
    /// 与 `groups` 同下标：玩家号（快照/诊断用；轮转本身不看它）。
    players: Vec<i64>,
    /// 当前玩家游标（**未知**项：原版是 `HashMap` 迭代序，`docs/109` §6-A）。
    cursor: usize,
    /// 同时回合制的收集阶段（`docs/141` §1）。
    round: Option<RoundCollection<i64>>,
    /// **联机局那一台 `TurnManager`** 的注册台账（T117；字段语义见 [`OnlineTurn`]）。
    ///
    /// 它不参与回合轮转（轮转看 `groups`/`cursor`），只记录"本局开始时把容器里那一台
    /// 换成空表"这件事的结果，供 `online_turn_state()` 自检与 `docs/06-verification.md` (6-161) 的读数。
    online: OnlineTurn,
}

#[godot_api]
impl IRefCounted for GwTurnDriver {
    fn init(base: Base<RefCounted>) -> Self {
        Self {
            base,
            groups: Vec::new(),
            players: Vec::new(),
            cursor: 0,
            round: None,
            online: OnlineTurn::default(),
        }
    }
}

#[godot_api]
impl GwTurnDriver {
    /// 装表。`groups` = `[{player: int, soldiers: Array[int]}, …]`，顺序即玩家顺序；
    /// `soldiers` 放的是**调用方的士兵下标**（本类不解释它的含义）。
    /// 重复调用会重置游标（换局时用）。
    #[func]
    fn setup(&mut self, groups: VarArray) {
        self.groups.clear();
        self.players.clear();
        self.cursor = 0;
        self.round = None;
        for i in 0..groups.len() {
            let Some(g) = groups.get(i) else { continue };
            let g = g.to::<VarDictionary>();
            let player = dict_int(&g, "player", -1);
            let list = g.get("soldiers").map(|v| v.to::<VarArray>());
            let mut ids: Vec<i64> = Vec::new();
            if let Some(list) = list {
                for k in 0..list.len() {
                    if let Some(v) = list.get(k) {
                        ids.push(v.to::<i64>());
                    }
                }
            }
            self.push_group(player, &ids);
        }
    }

    /// 按"每个士兵属于哪个玩家"装表（顺序 = 士兵下标）。省掉调用方在 GDScript 里
    /// 归组的那 20 行：玩家顺序 = **首次出现**的顺序。
    #[func]
    fn setup_flat(&mut self, owners: VarArray) {
        self.groups.clear();
        self.players.clear();
        self.cursor = 0;
        self.round = None;
        let mut order: Vec<i64> = Vec::new();
        let mut buckets: Vec<Vec<i64>> = Vec::new();
        for i in 0..owners.len() {
            let Some(v) = owners.get(i) else { continue };
            let owner = v.to::<i64>();
            let slot = match order.iter().position(|p| *p == owner) {
                Some(s) => s,
                None => {
                    order.push(owner);
                    buckets.push(Vec::new());
                    order.len() - 1
                }
            };
            buckets[slot].push(i as i64);
        }
        for (slot, player) in order.iter().enumerate() {
            self.push_group(*player, &buckets[slot]);
        }
    }

    /// 追一张表（`setup` / `setup_flat` 共用）。
    fn push_group(&mut self, player: i64, soldiers: &[i64]) {
        let mut turns = PlayerTurns::new(Vec::new());
        for sid in soldiers {
            turns.add(*sid + SOLDIER_ID_SHIFT);
        }
        self.players.push(player);
        self.groups.push(turns);
    }

    /// 全灭/空表时原版广播的哨兵值（`0x464016` 的 `movl $0x0`）。旧 `.gd` 是常量。
    #[func]
    fn soldier_id_none(&self) -> i64 {
        SOLDIER_ID_NONE
    }

    /// 开局第一个射手：**不先自增**（`setup` 把每张表的游标放在 0，语义是"0 号正握着这一回合"）。
    ///
    /// ⚠️ 原版的**初始游标**未定（`docs/109` §6-A：三例吻合 0，`1782763022` 首取 `2509` 不符）。
    #[func]
    fn first_shooter(&mut self, alive: VarArray) -> i64 {
        self.cursor = 0;
        if self.groups.is_empty() {
            return -1;
        }
        if let Some(id) = self.groups[0].current() {
            if alive_at(&alive, id - SOLDIER_ID_SHIFT) {
                return id - SOLDIER_ID_SHIFT;
            }
        }
        self.next_shooter(alive)
    }

    /// 找下一个射手：玩家游标先自增，再让那个玩家的士兵表按 `0x463da0` 的规则转。
    ///
    /// 返回**士兵下标**；`-1` = 一张能开火的表都没有（全灭 / 空表）。
    #[func]
    fn next_shooter(&mut self, alive: VarArray) -> i64 {
        let n = self.groups.len();
        if n == 0 {
            return -1;
        }
        if self.cursor >= n {
            self.cursor %= n;
        }
        for _ in 0..n {
            // ① 玩家之间先换手（这一层的顺序是**未知**项，见文件头）。
            self.cursor = (self.cursor + 1) % n;
            let turns = &mut self.groups[self.cursor];
            if turns.is_empty() {
                continue; // 这个玩家没有士兵 ⇒ 换下一个
            }
            // ②③④ 该玩家的士兵表：先自增再取、判活、最多试 len 次（`0x463f40`–`0x463fca`）。
            match turns.next_shooter(|id| alive_at(&alive, id - SOLDIER_ID_SHIFT)) {
                Some(SOLDIER_ID_NONE) => return -1, // ⑤ 全灭
                Some(id) => return id - SOLDIER_ID_SHIFT,
                None => {}
            }
        }
        -1 // ⑤ 没有任何活人
    }

    /// 当前射手（上一次 `first_shooter()` / `next_shooter()` 的结果）。没调过返回 `-1`。
    #[func]
    fn current_shooter(&self) -> i64 {
        if self.cursor >= self.groups.len() {
            return -1;
        }
        match self.groups[self.cursor].current() {
            Some(id) => id - SOLDIER_ID_SHIFT,
            None => -1,
        }
    }

    /// 只读快照（自检/诊断），键与旧 `.gd` 的 `snapshot()` 一致。
    #[func]
    fn snapshot(&self) -> VarDictionary {
        let mut players = VarArray::new();
        for (i, turns) in self.groups.iter().enumerate() {
            let mut row = VarDictionary::new();
            row.set("player", self.players[i]);
            let soldiers: Vec<i64> =
                turns.soldiers().iter().map(|id| id - SOLDIER_ID_SHIFT).collect();
            row.set("soldiers", &int_array(&soldiers));
            row.set("index", turns.index() as i64);
            players.push(&row);
        }
        let mut d = VarDictionary::new();
        d.set("cursor", self.cursor as i64);
        d.set("players", &players);
        d.set("count", self.groups.len() as i64);
        d.set("round_open", self.round.is_some());
        d.set("round_complete", self.round.as_ref().map(|r| r.is_complete()).unwrap_or(false));
        d
    }

    // ---- 联机局的那一台 `TurnManager`（T117，`docs/06-verification.md` (6-161)）--------------------

    /// **联机局开始**：把容器里那一台 `TurnManager` 换成一间**新的空表**。
    ///
    /// 原版这一台是 `GraphwarGameClient::new`（x86 **`0x517690`**）注册的
    /// （`0x517cbe new` + `0x517cc9 add_module::<GraphwarTurnManager>`，容器存 `GameClient+0x40`
    /// 的 `0x517f1d`），而 `GraphwarGameClient::new` 只被 `GraphwarBackend::start_client_to_*`
    /// 三个函数调用（`0x514f20` / `0x515590` / `0x5159a0`，经 GOT 槽 `0x9bc458`）
    /// ⇒ **一台客户端一局**。所以本方法应该在**联机局开始**时被调一次。
    ///
    /// 为什么我方必须显式做这一步：容器是进程级单例（[`install_kernel_bus`]），装配时灌了
    /// 2 个演示玩家、且跨局复用 ⇒ 不重注册就会让线上 `TurnInfo` 写进"演示 + 上一局"那一台
    /// （改前实测：同时回合支返回 `[1, 2, 229]`，见模块顶部注释）。
    ///
    /// **结转 `turn_mode`**：原版的容器在**任何事件之前**就建好（`GameClient::new`），
    /// `TurnModeInfo` 必然落在新实例上；我方单例可能已经在握手期收过它 ⇒ 新实例继承旧实例的
    /// 模式，等于"把时序排成原版那样"。玩家表 / 出场序表 / 游标**一律清空**
    /// （原版 `new` 里本来就没有玩家数据，只有 2 条 `subscribe`）。
    ///
    /// 返回 `false` = 注册后的自检没过（取不回来 / 不是空表），原因见 `online_turn_state()` 的 `error`。
    #[func]
    fn online_begin_match(&mut self) -> bool {
        self.online.match_id += 1;
        // T120：先按注册序替换其余 21 槽并重建 DemoSession，再替换第 13 槽，
        // 使 GraphwarTurnManager 的 2 条订阅绑定到本局新的事件处理器上。
        self.online.modules = register_fresh_online_match_modules();
        let (mode, players, check) = register_fresh_online_turn_manager();
        self.online.carried_mode = mode;
        self.online.replaced_players = players;
        // 台账口径：`TurnManager` 那一行由上面那支负责，这里把它的读数补进去，
        // 使 22 行都能看到"改前/改后"。
        for reset in self.online.modules.resets.iter_mut() {
            if reset.name == "GraphwarTurnManager" {
                reset.before = Some(players);
                reset.after = Some(
                    read_online_turn_snapshot()
                        .map(|s| s.players.len() as i64)
                        .unwrap_or(-1),
                );
            }
        }
        match check {
            Ok(()) => {
                self.online.ok = true;
                self.online.error.clear();
                true
            }
            Err(why) => {
                self.online.ok = false;
                self.online.error = why;
                false
            }
        }
    }

    /// **22 个模块的每局重建台账**（T120 的只读验收口；原版没有这个结构）。
    ///
    /// 键：`count`（重建了几台）/ `ok`（其中注册成功的几台）/ `match_id` /
    /// `complete`（"重建 ∪ 跳过 = 原版 22 型"这一条自检过没过）/ `complete_error` /
    /// `names`（重建顺序，= 原版注册序）/ `before` / `after`（逐台的"改前 / 改后"状态量，
    /// `-1` = 没取到、`-2` = 该模块没有表长口径）/ `skipped`（没重建的与理由）。
    ///
    /// ⚠️ 只读诊断，**不是**界面取数源。
    #[func]
    fn online_modules_state(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        let modules = &self.online.modules;
        let (rebuilt, skipped) = modules.tallies();
        d.set("match_id", self.online.match_id);
        d.set("count", rebuilt as i64);
        d.set("ok", modules.ok_count() as i64);
        d.set("skipped_count", skipped as i64);
        let mut names = VarArray::new();
        let mut before = VarArray::new();
        let mut after = VarArray::new();
        let mut oks = VarArray::new();
        for reset in &modules.resets {
            names.push(&GString::from(reset.name));
            before.push(reset.before.unwrap_or(-2));
            after.push(reset.after.unwrap_or(-2));
            oks.push(reset.ok);
        }
        d.set("names", &names);
        d.set("before", &before);
        d.set("after", &after);
        d.set("resets_ok", &oks);
        let mut skips = VarArray::new();
        for (name, why) in &modules.skipped {
            let mut row = VarDictionary::new();
            row.set("name", &GString::from(*name));
            row.set("why", &GString::from(*why));
            skips.push(&row);
        }
        d.set("skipped", &skips);
        match modules.verify_complete() {
            Ok(()) => {
                d.set("complete", true);
                d.set("complete_error", &GString::new());
            }
            Err(why) => {
                d.set("complete", false);
                d.set("complete_error", &GString::from(why.as_str()));
            }
        }
        d
    }

    /// 读**容器里那一台** `TurnManager` 的状态（只读口，供自检/验收核对）。
    ///
    /// 键：`installed`（容器装没装）/ `found`（容器里有没有这一型）/ `match_id` /
    /// `carried_mode` / `replaced_players` / `ok` / `error` /
    /// `players`（`get_current_turn_players` `0x4627c0`）/ `soldiers`（`0x4628d0`）/
    /// `order`（出场序表）/ `current_player`（游标那一格）/ `mode`（`TurnData[+0x58]`）。
    ///
    /// ⚠️ 这是**读路径对等物**，**不是**界面取数源：播放屏仍以 `room["turn"]` 为准
    /// （T104 `docs/06-verification.md` (6-150.3.4) 的"只写不读"建议；换源要单独量像素）。
    #[func]
    fn online_turn_state(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        d.set("match_id", self.online.match_id);
        d.set("carried_mode", i64::from(self.online.carried_mode.byte()));
        d.set("replaced_players", self.online.replaced_players);
        d.set("ok", self.online.ok);
        d.set("error", &GString::from(self.online.error.as_str()));
        let Some(snap) = read_online_turn_snapshot() else {
            // 区分"通道没装"与"容器里没有这一型"：两者都是拿不到，但原因不同。
            d.set("installed", kernel_bus().is_some());
            d.set("found", false);
            return d;
        };
        d.set("installed", true);
        d.set("found", true);
        d.set("players", &int_array(&snap.players));
        d.set("soldiers", &int_array(&snap.soldiers));
        d.set("order", &int_array(&snap.order));
        d.set("current_player", snap.current_player);
        d.set("mode", i64::from(snap.mode_byte));
        d
    }

    /// **容器里那一台** `TurnManager::is_on_turn`（x86 `0x462b50`）的直接读数（T124）。
    ///
    /// 这是**准备圈判据的取数口**：原版 `EntityDrawer::draw` 在 `0x4b31ac` 调的就是它，
    /// 返回值在 `0x4b34c3 test bl,bl` 消费（假 ⇒ `je 0x4b37f0`，这一具的 3 段弧与箭头都不画）。
    /// 语义（逐指令，`docs/06-verification.md` (6-169.2)）= `id ∈ get_current_turn_soldiers() ∪ get_current_turn_players()`：
    /// 顺序回合下 = 当前玩家 + 它那一具士兵；**同时回合下 = 每个玩家 + 每个玩家那一具士兵**
    /// （⇒ 同回合可以有多具"在回合内"）。
    ///
    /// `false` 的三种情形：容器没装 / 容器里没有这一型 / `id` 真不在两个集合里。
    /// 界面侧不靠它取数（判据在 Rust 的 `EntityDrawer::draw` 里做），这个口是给自检与
    /// 验收脚本断言"容器那一台现在认为谁在回合内"用的。
    #[func]
    fn online_on_turn(&self, id: i64) -> bool {
        let Ok(entity_id) = u32::try_from(id) else {
            return false;
        };
        let Some(bus) = kernel_bus() else {
            return false;
        };
        let container = bus.borrow().wiring().container();
        let guard = container.borrow();
        let Some(tm) = guard.get_module::<GraphwarTurnManager>() else {
            return false;
        };
        let on_turn = tm.borrow().is_on_turn(entity_id);
        on_turn
    }

    // ---- 同时回合制的收集阶段（`RoundCollection`，`docs/141` §1）----------------

    /// 开一轮：`announced` = 本回合该交的玩家（公告顺序）。旧实现是
    /// `_shot_queue` + `_all_alive_players_shot()` 那套旁路判断。
    ///
    /// **不计时**（`deadline = None`）。要接"有人不交怎么办"的兜底，用
    /// [`GwTurnDriver::round_open_with_deadline`]；见 `docs/06-verification.md` (6-148) 的 P1-*。
    #[func]
    fn round_open(&mut self, announced: VarArray) {
        let ids = ids_of(&announced);
        self.round = Some(RoundCollection::new(ids, None));
    }

    /// 开一轮并**给一个截止**（`deadline_ticks` = 本回合能等多久，单位 tick；`< 0` = 不计时）。
    ///
    /// 判据出处（**逐位**，`docs/06-verification.md` (6-148) P1-1）：`Match::handle_tick`（x86 **`0x470840`**）
    /// 的 ②段 —— `0x4709dc cmp ebp,edx` / `0x4709de jb`（`jb` 是无符号"<"⇒ 跳过）⇒
    /// **`now_tick >= end_of_turn_tick`** 才把"已提交的"打出去（`0x4709ec call 0x470eb0 fire_functions`）。
    /// 我方 [`crate::_scaffold::turn_probe::RoundCollection::expired`] 的边界与之一致（`>=`），
    /// 所以这里**只接 deadline，不改边界**。
    ///
    /// `now_tick` 的轴：与 `deadline_ticks` **同一根**。本地局没有服务端 `EndOfTurnInfo`
    /// （截止由 `GwTurnClock` 的 `TimeMode` 时长给），所以两边都用"本回合已过多少 tick"：
    /// 原版的 `now − end` 与我方的 `已过 − 时长` 只差一个常量 ⇒ 比较结果逐位等价
    /// （`docs/06-verification.md` (6-148) P1-3）。
    #[func]
    fn round_open_with_deadline(&mut self, announced: VarArray, deadline_ticks: i64) {
        let ids = ids_of(&announced);
        let deadline = if deadline_ticks < 0 { None } else { Some(deadline_ticks) };
        self.round = Some(RoundCollection::new(ids, deadline));
    }

    /// 现在这一轮有没有开（= 上一次 `round_open*` 之后还没 `round_reset()`）。
    #[func]
    fn round_is_open(&self) -> bool {
        self.round.is_some()
    }

    /// 这一轮的截止 tick；`-1` = 不计时（`TimerInf` 那档，面板按计时标志最低位决定是否显示倒计时）。
    #[func]
    fn round_deadline(&self) -> i64 {
        match self.round.as_ref() {
            Some(r) => r.deadline().unwrap_or(-1),
            None => -1,
        }
    }

    /// **到点了没有**（`now_tick >= deadline`；`docs/06-verification.md` (6-148) P1-2 的边界）。
    #[func]
    fn round_expired(&self, now_tick: i64) -> bool {
        self.round.as_ref().map(|r| r.expired(now_tick)).unwrap_or(false)
    }

    /// **该不该结算**：攒齐 **或** 到点（原版 `0x4709dc`–`0x4709ec` 那条判据的收集阶段版本）。
    ///
    /// 这一条就是"有人不交"的兜底 —— 没有它，公告集合里只要有一个不交的玩家
    /// （全灭 / 掉线 / P25 把公告改成"全部玩家"之后的死者）这一轮就**永远**结算不了。
    #[func]
    fn round_should_resolve(&self, now_tick: i64) -> bool {
        self.round.as_ref().map(|r| r.should_resolve(now_tick)).unwrap_or(false)
    }

    /// 收一发：`{accepted, complete, reason, waiting}`。
    ///
    /// `reason` 取 `accepted` / `duplicate` / `not_expected` / `closed`（= `SubmitResult`）。
    #[func]
    fn round_submit(&mut self, player: i64) -> VarDictionary {
        let mut out = VarDictionary::new();
        let Some(rc) = self.round.as_mut() else {
            out.set("accepted", false);
            out.set("complete", false);
            out.set("reason", &GString::from("no_round"));
            out.set("waiting", &VarArray::new());
            return out;
        };
        let res = rc.submit(player, player);
        let accepted = matches!(res, SubmitResult::Accepted);
        let reason = match res {
            SubmitResult::Accepted => "accepted",
            SubmitResult::Duplicate => "duplicate",
            SubmitResult::NotExpected => "not_expected",
            SubmitResult::Closed => "closed",
        };
        let waiting = rc.waiting_on();
        out.set("accepted", accepted);
        out.set("complete", rc.is_complete());
        out.set("reason", &GString::from(reason));
        out.set("waiting", &int_array(&waiting));
        out
    }

    /// 这一轮攒齐了吗。
    #[func]
    fn round_complete(&self) -> bool {
        self.round.as_ref().map(|r| r.is_complete()).unwrap_or(false)
    }

    /// 还在等谁（公告顺序）。
    #[func]
    fn round_waiting(&self) -> VarArray {
        match self.round.as_ref() {
            Some(r) => int_array(&r.waiting_on()),
            None => VarArray::new(),
        }
    }

    /// 关掉这一轮并把收集器清空（结算完 / 换局）。
    #[func]
    fn round_reset(&mut self) {
        if let Some(r) = self.round.as_mut() {
            r.close();
        }
        self.round = None;
    }
}

#[cfg(test)]
mod tests {
    //! 这些单测**不碰引擎**：它们只钉"编号换算"与"空表语义"这两件本文件自己引入的事
    //! （`PlayerTurns` 的轮转规则本身有它自己的单测）。`VarArray` 之类需要引擎初始化，
    //! 所以这里不测 `#[func]` 的搬运层，那部分由 `client/tools/play_flow_check.gd` 覆盖。

    use super::{parse_turn_event, SOLDIER_ID_SHIFT};

    /// 装一条**新的**内核通道（每个测试一条，互不干扰；`KERNEL_BUS` 是 thread-local，
    /// libtest 每个测试一个新线程 ⇒ 不会互相踩）。
    fn fresh_bus() -> std::rc::Rc<std::cell::RefCell<crate::_scaffold::root_wiring::KernelBus>> {
        crate::_scaffold::root_wiring::uninstall_kernel_bus();
        crate::_scaffold::root_wiring::install_kernel_bus()
    }

    #[test]
    fn replacing_a_match_isolates_callbacks_and_queued_payloads_even_if_old_handles_survive() {
        use crate::graphwar_event::{self as ge, GraphwarEvent};
        use std::rc::Rc;

        let bus = fresh_bus();
        let wiring = bus.borrow().wiring().clone();
        let old_queue = wiring.session_queue();
        let old_tick = wiring.tick_handler().unwrap();
        let old_conn = wiring.client_connection().unwrap();
        let old_game = wiring.game_state().unwrap();
        let old_plane = wiring.plane_pos_manager().unwrap();
        let old_function = wiring.function_manager().unwrap();
        let old_obstacles = wiring.obstacle_manager().unwrap();

        old_conn.borrow_mut().connection_id = Some(71);
        old_function.borrow_mut().set_function(91, "1", Some("1"));
        old_plane.borrow().set_position(91, [1.0, 2.0, 0.5].into());
        old_obstacles.borrow().add_obstacle([0.0, 0.0], 1.0);
        old_obstacles
            .borrow_mut()
            .queue_destroy_obstacle([0.0, 0.0], 1.0, 1);
        let result = super::register_fresh_online_match_modules();
        for (name, before) in [
            ("GraphwarClientConnectionHandler", 71),
            ("GraphwarFunctionManager", 1),
            ("GraphwarObstacleManager", 1),
            ("GraphwarPlanePosManager", 1),
        ] {
            let reset = result.resets.iter().find(|r| r.name == name).unwrap();
            assert_eq!(
                (reset.before, reset.after),
                (Some(before), Some(0)),
                "{name}"
            );
        }
        assert!(!Rc::ptr_eq(&old_queue, &wiring.session_queue()));
        assert!(Rc::ptr_eq(
            &bus.borrow().queue(),
            &wiring.plane_pos_manager().unwrap().borrow().event_queue
        ));
        assert_eq!(Rc::weak_count(&old_conn), 1);
        assert_eq!(Rc::weak_count(&old_tick), 1);
        assert_eq!(Rc::weak_count(&old_plane), 1);
        assert_eq!(Rc::weak_count(&old_game), 1);
        assert_eq!(Rc::weak_count(&old_obstacles), 1);
        old_tick.borrow_mut().tick();
        assert!(old_queue.borrow().len() > 0);
        assert!(wiring.pump_session().is_empty());
        assert_eq!(
            wiring
                .function_manager()
                .unwrap()
                .borrow()
                .get_function_text(91),
            None
        );
        assert!(!wiring
            .obstacle_manager()
            .unwrap()
            .borrow()
            .is_obstacle(&[0.0, 0.0].into()));

        wiring
            .session_queue()
            .borrow_mut()
            .add_event(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 98 }));
        wiring.tick_handler().unwrap().borrow_mut().tick();
        let events = wiring.pump_session();
        assert_eq!(
            events
                .iter()
                .filter(|e| matches!(e, GraphwarEvent::TickRequest(ge::TickRequestEvent {})))
                .count(),
            1
        );
        assert_eq!(
            wiring.client_connection().unwrap().borrow().connection_id,
            Some(98)
        );
        assert_eq!(old_conn.borrow().connection_id, Some(71));
        assert!(old_obstacles.borrow().is_obstacle(&[0.0, 0.0].into()));
        assert!(old_obstacles.borrow().pending_destroy.contains_key(&1));
    }

    #[test]
    fn decoded_events_use_the_live_sampling_and_obstacle_guards() {
        use crate::graphwar_event::{self as ge, GraphwarEvent};
        use crate::graphwar_remote_event_handler::GraphwarRemoteEventHandler;
        use std::rc::Rc;

        let bus = fresh_bus();
        let wiring = bus.borrow().wiring().clone();
        let queue = wiring.session_queue();
        let modules = Rc::downgrade(&wiring.container());
        wiring.pump_session();
        let dispatch = |raw: &[u8]| {
            let event = GraphwarEvent::deserialize(raw).unwrap();
            GraphwarRemoteEventHandler::handle_server_remote_event(event, &queue, &modules);
            wiring.pump_session()
        };
        dispatch(br#"{"NewConnection":{"connection_id":74}}"#);
        assert_eq!(wiring.client_connection().unwrap().borrow().connection_id, Some(74));

        let points = br#"{"FunctionPoints":{"owner_id":75,"start_x":-1.0,"start_y":0.0,"end_x":1.0}}"#;
        let functions = wiring.function_manager().unwrap();
        assert!(dispatch(points).is_empty());
        assert!(functions.borrow().get_function_points(75).is_none());
        let fired = dispatch(br#"{"FunctionFire":{"soldier_id":75}}"#);
        assert!(fired.iter().any(|e| matches!(
            e, GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 75 })
        )));
        dispatch(br#"{"FunctionInfo":{"owner_id":75,"function":"x","corrected_function":"0"}}"#);
        assert!(dispatch(points).is_empty());
        assert!(functions.borrow().get_function_points(75).is_none());
        dispatch(br#"{"TeamInfo":{"entity_id":75,"team":"Team1"}}"#);
        let output = dispatch(points);
        dispatch(br#"{"FunctionActive":{"owner_id":75,"active_tick":51}}"#);
        let f = functions.borrow();
        assert_eq!(f.get_function_text(75).as_deref(), Some("x"));
        assert_eq!(f.get_corrected_function_text(75).as_deref(), Some("0"));
        assert_eq!(f.get_function_active_tick(75), Some(51));
        let samples = f.get_function_points(75).unwrap();
        assert!(samples.len() > 2);
        assert!(samples.iter().all(|&(x, y)| (-1.0..=1.0).contains(&x) && y == 0.0));
        assert!(output.iter().any(|e| matches!(
            e, GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
                owner_id: 75, start_x: -1.0, start_y: 0.0, end_x
            }) if *end_x == samples.last().unwrap().0
        )));
        drop(f);

        let obstacles = wiring.obstacle_manager().unwrap();
        dispatch(br#"{"AddObstacle":{"pos_x":0.0,"pos_y":0.0,"radius":2.0}}"#);
        dispatch(br#"{"QueueDestroyObstacle":{"pos_x":0.0,"pos_y":0.0,"radius":0.5,"tick":2}}"#);
        let destroy = br#"{"DestroyObstacle":{"pos_x":0.0,"pos_y":0.0,"radius":0.5}}"#;
        assert!(dispatch(destroy).is_empty());
        assert!(obstacles.borrow().is_obstacle(&[0.0, 0.0].into()));
        for current_tick in [1, 2] {
            queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick }));
            let events = wiring.pump_session();
            assert_eq!(
                events.iter().any(|e| matches!(e, GraphwarEvent::DestroyObstacle(_))),
                current_tick == 2
            );
            assert_eq!(obstacles.borrow().is_obstacle(&[0.0, 0.0].into()), current_tick == 1);
        }
        assert!(matches!(dispatch(destroy).as_slice(), [GraphwarEvent::DestroyObstacle(_)]));
    }

    /// T117：**注册换掉的必须是一台空表**。
    ///
    /// 判据（`fixtures/client_flow2_plan.txt` P2-1）：
    /// 原版 `GraphwarTurnManager::new`（`0x463790`）体内只有 2 条 `subscribe`，**不写玩家表**
    /// ⇒ 新实例的 `turn_order` / `get_current_turn_players` / `get_current_turn_soldiers` 全空；
    /// 我方演示装配灌了 2 个玩家（`root_wiring.rs` 装配段 ⑬）⇒ 注册前那两个 getter 非空。
    /// `turn_mode` 按 P2-3 **结转**（原版时序：容器先建、`TurnModeInfo` 后到）。
    #[test]
    fn online_registration_replaces_the_demo_turn_manager_with_an_empty_one() {
        use super::{read_online_turn_snapshot, register_fresh_online_turn_manager};
        use crate::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};

        let bus = fresh_bus();
        // ① 演示装配：把模式拨到同时回合（这样 `players` 会返回**全部键**，污染可见）
        {
            let container = bus.borrow().wiring().container();
            let tm = container
                .borrow()
                .get_module::<GraphwarTurnManager>()
                .expect("演示装配里应有 TurnManager");
            tm.borrow_mut().set_turn_mode(TurnMode::SimultaneousTurns);
        }
        let demo = read_online_turn_snapshot().expect("演示装配里应有 TurnManager");
        assert_eq!(demo.players.len(), 2, "演示装配的 2 个玩家（实际 {:?}）", demo.players);
        assert_eq!(demo.mode_byte, 1, "拨成同时回合后 mode 字节应为 1");

        // ② 注册新的那一台
        let (mode, replaced, check) = register_fresh_online_turn_manager();
        assert_eq!(check, Ok(()), "注册后自检必须过（取得回来 + 空表）");
        assert_eq!(i64::from(mode.byte()), 1, "turn_mode 必须结转（P2-3）");
        assert_eq!(replaced, 2, "台账记的旧玩家表条数");

        // ③ 新实例：三个口全空，模式仍同时回合
        let fresh = read_online_turn_snapshot().expect("注册后必须取得回来");
        assert!(fresh.players.is_empty(), "新实例的 players 必须空（实际 {:?}）", fresh.players);
        assert!(fresh.soldiers.is_empty(), "新实例的 soldiers 必须空（实际 {:?}）", fresh.soldiers);
        assert!(fresh.order.is_empty(), "新实例的出场序表必须空（实际 {:?}）", fresh.order);
        assert_eq!(fresh.current_player, -1, "空表没有当前玩家");
        assert_eq!(fresh.mode_byte, 1, "结转过来的模式（同时回合）");
    }

    /// T117：注册之后 `set_turn` 写到的是**容器里的那一台**，且同时回合支不再泄漏演示玩家。
    ///
    /// 判据（`fixtures/client_flow2_plan.txt` P3-1 / P3-2）：
    /// 改前实测 = `players=[1, 2, 229]`（演示玩家 1/2 泄漏）、`soldiers=[1, 3, 230]`；
    /// 改后 = `players=[229]`、`soldiers=[230]`、`order=[229]`、`current=229`。
    /// 写入口走的是**容器**（= 原版 `0x3e313b get_module_wk` → `0x3e3170 set_turn` 的宿主），
    /// 不是本类自己 new 的一份。
    #[test]
    fn set_turn_lands_in_the_container_instance_after_registration() {
        use super::{read_online_turn_snapshot, register_fresh_online_turn_manager};
        use crate::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};

        let bus = fresh_bus();
        {
            let container = bus.borrow().wiring().container();
            let tm = container
                .borrow()
                .get_module::<GraphwarTurnManager>()
                .expect("演示装配里应有 TurnManager");
            tm.borrow_mut().set_turn_mode(TurnMode::SimultaneousTurns);
            // 改前形态：演示那一台收一条线上 `TurnInfo` ⇒ 同时回合支把 1/2 一起返回
            tm.borrow_mut().set_turn(229, 230);
        }
        let mut polluted = read_online_turn_snapshot().expect("演示那一台");
        polluted.players.sort_unstable();
        assert_eq!(polluted.players, vec![1, 2, 229], "改前：演示玩家泄漏（P3-2 的改前读数）");

        // 注册（局开始）⇒ 同一对载荷再走一次
        let _ = register_fresh_online_turn_manager();
        {
            let container = bus.borrow().wiring().container();
            let tm = container
                .borrow()
                .get_module::<GraphwarTurnManager>()
                .expect("注册后的那一台");
            tm.borrow_mut().set_turn(229, 230);
        }
        let clean = read_online_turn_snapshot().expect("注册后的那一台");
        assert_eq!(clean.players, vec![229], "改后：只剩线上载荷这一个玩家（P3-2）");
        assert_eq!(clean.soldiers, vec![230], "改后：只剩线上载荷这一个士兵");
        assert_eq!(clean.order, vec![229], "出场序表只由 set_turn 追加");
        assert_eq!(clean.current_player, 229, "游标指向刚公告的玩家（0x463a7a）");
    }

    // ---- T120：每局重建的 22 个模块 -----------------------------------------
    //
    // 判据链见 `docs/06-verification.md` (6-165.2)：22 条 `add_module` 全在 `GraphwarGameClient::new`
    // （`0x517690`）里 ⇒ 原版每局一套新的。下面三条钉的是"我方也这样做，且结转项对"。

    /// T120：**重建集合必须正好是原版那 22 型**（一个不多、一个不少）。
    ///
    /// 判据不是本文件自己的清单：`Wired::ALL` 来自 `graphwar_module_container::MODULES`
    /// 的 22 型，`REGISTRATION_SITES[0].count` 是 `GraphwarGameClient::new` 的
    /// `add_module` 条数（本轮实测 22，见 §165.2）。
    #[test]
    fn the_rebuilt_set_is_exactly_the_twenty_two_registered_by_game_client_new() {
        use super::register_fresh_online_match_modules;
        use crate::_scaffold::root_wiring::Wired;
        use crate::_scaffold::re_meta::graphwar_module_container::REGISTRATION_SITES;

        let _ = fresh_bus();
        let modules = register_fresh_online_match_modules();
        let (rebuilt, skipped) = modules.tallies();
        assert_eq!(rebuilt + skipped, Wired::ALL.len(), "重建 ∪ 跳过 必须等于装配点那 22 型");
        assert_eq!(Wired::ALL.len(), 22, "`GraphwarGameClient::new` 注册 22 型（`Wired::ALL`）");
        assert_eq!(
            REGISTRATION_SITES[0].count, 22,
            "原版 `0x517690` 的 add_module 调用条数（`REGISTRATION_SITES[0]`）"
        );
        assert_eq!(
            modules.verify_complete(),
            Ok(()),
            "重建集合 ∪ 跳过集合必须与原版 22 型逐一对应"
        );
        assert_eq!(modules.ok_count(), rebuilt, "每一台重建后都必须能按类型取回：{:?}", modules);
        assert_eq!((rebuilt, skipped), (22, 0));
        // 顺序 = 原版注册序（`add_module` 进 HashMap，顺序无语义；照抄是为了可核对）。
        let names: Vec<&str> = modules.resets.iter().map(|r| r.name).collect();
        assert_eq!(names.first(), Some(&"GraphwarTickHandler"));
        assert_eq!(names.last(), Some(&"GraphwarRankManager"));
        assert_eq!(names[1], "GraphwarClientConnectionHandler");
        assert_eq!(names[12], "GraphwarTurnManager");
    }

    /// T120：**演示装配的残留必须全部消失**（重建前非空 → 重建后空）。
    ///
    /// 改前的读数就是"跨局残留"的量化：`PlayerManager` 2 / `SoldierManager` 3 /
    /// `TeamManager` 2 / `TurnManager` 出场序 2（`root_wiring.rs` 装配段 ④⑤⑩⑬ 的
    /// `DEMO_PLAYERS`）。改后必须全 0 —— 原版 22 个 `::new` 里没有一条写这些表
    /// （`0x455410` / `0x455760` / `0x3c1fc0` / `0x463790` 的订阅只有
    /// `new_connection_event` + `entity_removed_event`）。
    #[test]
    fn every_demo_residue_is_gone_after_the_per_match_registration() {
        use super::{read_online_turn_snapshot, register_fresh_online_match_modules,
                    register_fresh_online_turn_manager};
        use crate::_scaffold::root_wiring::Wired;
        use crate::graphwar_player_manager::GraphwarPlayerManager;
        use crate::graphwar_soldier_manager::SoldierTable;
        use crate::graphwar_team_manager::TeamTable;

        let bus = fresh_bus();
        let container = bus.borrow().wiring().container();
        // 演示那一台拨成**同时回合**：这样 `get_current_turn_players`（`0x4627c0`）返回
        // 玩家表**全部键** ⇒ 演示玩家可见（T117 §161.5.1 用的就是这条口径）。
        {
            let g = container.borrow();
            g.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>()
                .expect("演示装配里应有 TurnManager")
                .borrow_mut()
                .set_turn_mode(crate::graphwar_turn_manager::TurnMode::SimultaneousTurns);
        }
        let count = |w: Wired| -> Option<i64> {
            let g = container.borrow();
            Some(match w {
                Wired::PlayerManager => g.get_module::<GraphwarPlayerManager>()?.borrow().len() as i64,
                Wired::SoldierManager => g.get_module::<SoldierTable>()?.borrow().len() as i64,
                Wired::TeamManager => g.get_module::<TeamTable>()?.borrow().len() as i64,
                Wired::TurnManager => g
                    .get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>()?
                    .borrow()
                    .get_current_turn_players()
                    .len() as i64,
                _ => return None,
            })
        };
        // ① 改前：演示装配的残留
        assert_eq!(count(Wired::PlayerManager), Some(2), "演示玩家 2 个");
        assert_eq!(count(Wired::SoldierManager), Some(3), "演示士兵 3 个（1/2 号属玩家 1，3 号属玩家 2）");
        assert_eq!(count(Wired::TeamManager), Some(2), "演示队伍 2 条");
        assert_eq!(count(Wired::TurnManager), Some(2), "演示回合表 2 个玩家（同时回合支把整表返回）");

        // ② 局开始。按注册顺序替换 22 槽。
        let modules = register_fresh_online_match_modules();
        let _ = register_fresh_online_turn_manager();
        assert_eq!(modules.ok_count(), modules.resets.len(), "全部取回成功：{:?}", modules);

        // ③ 改后：残留为 0
        assert_eq!(count(Wired::PlayerManager), Some(0), "PlayerManager 表必须空");
        assert_eq!(count(Wired::SoldierManager), Some(0), "SoldierManager 表必须空");
        assert_eq!(count(Wired::TeamManager), Some(0), "TeamManager 表必须空");
        let turn = read_online_turn_snapshot().expect("注册后必须取得回来");
        assert!(turn.order.is_empty(), "TurnManager 出场序表必须空（实际 {:?}）", turn.order);
        assert!(turn.players.is_empty(), "TurnManager 玩家表必须空（实际 {:?}）", turn.players);
        // 台账的"改前/改后"读数必须与上面手读的一致。
        let by_name = |n: &str| modules.resets.iter().find(|r| r.name == n).cloned();
        assert_eq!(by_name("GraphwarPlayerManager").unwrap().before, Some(2));
        assert_eq!(by_name("GraphwarPlayerManager").unwrap().after, Some(0));
        assert_eq!(by_name("GraphwarTeamManager").unwrap().before, Some(2));
        assert_eq!(by_name("GraphwarTeamManager").unwrap().after, Some(0));
    }

    /// T120：**该结转的结转**（原版时序：容器在任何事件之前就建好，所以"那时到不了的数据"
    /// 才该清空）；**不该结转的一个都不许带过去**。
    #[test]
    fn the_transport_state_is_carried_over_but_the_match_state_is_not() {
        use super::{register_fresh_online_match_modules, register_fresh_online_turn_manager};
        use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
        use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
        use crate::graphwar_player_manager::GraphwarPlayerManager;
        use crate::graphwar_tick_handler::GraphwarTickHandler;
        use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
        use std::rc::Rc;

        let bus = fresh_bus();
        let container = bus.borrow().wiring().container();
        // ① 把"握手期可能已经收到"的三样 + 两样对局数据写进演示实例
        let queue_before = {
            let g = container.borrow();
            let mode = g.get_module::<GraphwarModeManager>().expect("ModeManager");
            mode.borrow_mut().set_axis_mode(AxisMode::EveryFive);
            mode.borrow_mut().set_function_mode(FunctionMode::DiffEqFunction);
            mode.borrow_mut().set_time_mode(TimeMode::TimerInf);
            let local = g.get_module::<GraphwarLocalPlayerManager>().expect("LocalPlayerManager");
            local.borrow().config.as_ref().unwrap().borrow_mut().name = String::from("cmdgz");
            local.borrow_mut().connection_id = Some(0);
            local.borrow_mut().player_ids.push(229); // 对局数据 ⇒ 该清
            let players = g.get_module::<GraphwarPlayerManager>().expect("PlayerManager");
            players.borrow_mut().add_player(229, 7); // 对局数据 ⇒ 该清
            let tick = g.get_module::<GraphwarTickHandler>().expect("TickHandler");
            tick.borrow_mut().current_tick = 42; // 对局内状态 ⇒ 该清
            Rc::clone(&g.get_module::<GraphwarPlanePosManager>().expect("PlanePos").borrow().event_queue)
        };

        // ② 局开始
        let _ = register_fresh_online_match_modules();
        let _ = register_fresh_online_turn_manager();

        // ③ 结转的：三个模式 / 本机配置 / 事件队列 `Rc`（同一个对象，不是复制一份通道）
        {
            let g = container.borrow();
            let mode = g.get_module::<GraphwarModeManager>().expect("ModeManager");
            let mode = mode.borrow();
            assert_eq!(mode.axis_mode, AxisMode::EveryFive, "axis_mode 必须结转");
            assert_eq!(mode.function_mode, FunctionMode::DiffEqFunction, "function_mode 必须结转");
            assert_eq!(mode.time_mode, TimeMode::TimerInf, "time_mode 必须结转");
            let local = g.get_module::<GraphwarLocalPlayerManager>().expect("LocalPlayerManager");
            let local = local.borrow();
            assert_eq!(local.local_profile().name, "cmdgz", "本机配置必须结转（不是对局数据）");
            assert!(local.player_ids.is_empty(), "`player_ids` 是对局数据 ⇒ 必须清空");
            assert_eq!(local.connection_id, None, "新对局清空旧连接号");
            let plane = g.get_module::<GraphwarPlanePosManager>().expect("PlanePos");
            let plane_mgr = plane.borrow();
            assert!(
                Rc::ptr_eq(&plane_mgr.event_queue, &queue_before),
                "事件队列必须结转成**同一条** `Rc`（原版由 GameClient 持有并共享）"
            );
            assert!(plane_mgr.data.lock().map(|d| d.positions.is_empty()).unwrap_or(false), "位置表必须空");
            let tick = g.get_module::<GraphwarTickHandler>().expect("TickHandler");
            assert_eq!(tick.borrow().current_tick, 0, "时钟 tick 计数不许带过去");
            let players = g.get_module::<GraphwarPlayerManager>().expect("PlayerManager");
            assert_eq!(players.borrow().len(), 0, "玩家表不许带过去");
            // 正面证据式的两条：`FunctionManager::new`（0x5236e0）**0 条 subscribe**，
            // `ObstacleManager::new`（0x3f2360）1 条 tick_event —— 两者都只建空表。
            let _ = g.get_module::<GraphwarTickHandler>(); // 类型可查（槽里装的是原版类型）
        }
    }

    #[test]
    fn soldier_index_shift_avoids_the_sentinel() {
        // 原版 0 是"全灭"哨兵（0x464016），`PlayerTurns::add` 拒收 0
        // ⇒ 界面侧的 0 号士兵必须以内部 id 1 出现，返回时 −1 换回。
        assert_eq!(SOLDIER_ID_SHIFT, 1);
        assert_eq!(0 + SOLDIER_ID_SHIFT, 1, "0 号士兵的内部 id 必须非 0");
        assert_eq!(7 - SOLDIER_ID_SHIFT, 6, "返回值 = 内部 id − 1");
    }

    /// `GwTurnState` 的字符串事件表必须覆盖 `TurnEvent` 的**每一个**变体。
    ///
    /// 这一条防的是"Rust 侧加了变体、GDScript 侧的名字表没跟上"：
    /// 迁移表本体在 `turnstate::next_state`（有它自己的真值序列测试），这里只钉
    /// **名字 → 变体**这一层，纯逻辑、不碰引擎。
    #[test]
    fn turn_event_names_cover_every_variant() {
        use crate::_scaffold::turnstate::TurnEvent;
        let all = [
            ("fire", TurnEvent::Fire),
            ("results_computed", TurnEvent::ResultsComputed),
            ("activate", TurnEvent::Activate),
            ("turn_ended", TurnEvent::TurnEnded),
            ("game_ended", TurnEvent::GameEnded),
            ("game_started", TurnEvent::GameStarted),
            ("reset", TurnEvent::Reset),
        ];
        for (name, ev) in all {
            assert_eq!(parse_turn_event(name), Some(ev), "事件名 `{name}` 必须映射到 {ev:?}");
        }
        assert_eq!(parse_turn_event("nope"), None, "不认识的名字必须给 None（不改状态）");
        // 反向：每个 `TurnEvent` 变体都得有一个名字（少一个就等于 GDScript 永远发不出它）。
        for ev in all.iter().map(|(_, e)| *e) {
            assert!(
                all.iter().any(|(n, e)| *e == ev && parse_turn_event(n) == Some(ev)),
                "{ev:?} 没有对应的名字"
            );
        }
    }

    // ---- T124：渲染侧回合判据换源（`is_on_turn` 0x462b50 的真实取值） ------------
    //
    // 判据出处（`docs/06-verification.md` (6-169.2)，逐指令）：`is_on_turn(id)` ⇔
    // `id ∈ get_current_turn_soldiers() ∪ get_current_turn_players()`（`0x462b64`/`0x462b85`
    // 先查 soldiers、`0x462bac`/`0x462bd5` 再查 players、`0x462bfe` 两个都不中返回 0）。
    // 下面两条测试**不是**用我方实现的输出当期望值：输入是**两份真回放**里的事件序列，
    // 期望值是从两个 getter 的分支语义（顺序支 `0x462ab4` 一具 / 同时支 `0x4629bc` 每玩家一具）
    // 读出来的。

    /// 容器里那一台 `GraphwarTurnManager`（新注册的、空表）。
    fn fresh_online_turn_manager() -> std::rc::Rc<std::cell::RefCell<
        crate::graphwar_turn_manager::GraphwarTurnManager,
    >> {
        use super::register_fresh_online_turn_manager;
        let bus = fresh_bus();
        let _ = register_fresh_online_turn_manager();
        let container = bus.borrow().wiring().container();
        let tm = container
            .borrow()
            .get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>()
            .expect("注册后容器里必须有 TurnManager");
        tm
    }

    /// 顺序回合（输入 = `fixtures/frame_match_events.txt` 里的那两条，与真回放
    /// `1793897298` 逐字节相同）：**只有公告的那一具士兵 + 它的玩家**在回合内。
    ///
    /// 这条同时钉住三件容易写错的事：① 同一玩家的**别的**士兵不算（`231`）；
    /// ② 玩家 id 自己**算**（players 那一支，`0x462bd5`）；③ 靶子 id 不算（`232`）。
    #[test]
    fn is_on_turn_in_a_sequential_match_is_only_the_announced_soldier_and_its_player() {
        use crate::graphwar_turn_manager::TurnMode;

        let tm = fresh_online_turn_manager();
        {
            let mut m = tm.borrow_mut();
            // {"TurnModeInfo":{"turn_mode":"SequentialTurns"}}
            m.set_turn_mode(TurnMode::SequentialTurns);
            // {"TurnInfo":{"player_id":229,"soldier_id":230}}
            m.set_turn(229, 230);
        }
        let m = tm.borrow();
        assert_eq!(m.get_current_turn_players(), vec![229], "顺序支 players = 当前玩家一个");
        assert_eq!(m.get_current_turn_soldiers(), vec![230], "顺序支 soldiers = 它那一具");
        assert!(m.is_on_turn(230), "公告的士兵在回合内");
        assert!(m.is_on_turn(229), "玩家 id 也在（players 那一支，0x462bd5）");
        assert!(!m.is_on_turn(231), "同一玩家的**另一具**士兵不在回合内（本剧本第 2 具）");
        assert!(!m.is_on_turn(232), "靶子 id 不在回合内");
        assert!(!m.is_on_turn(0), "0 是全场哨兵（0x464016），从不在两个集合里");
    }

    /// **同时回合 + 多士兵**（输入 = 真回放 `1782642582` 的前两轮）：每回合有
    /// **每个玩家各一具**在回合内，且玩家的"当前士兵"会随公告移动 ⇒ 我方换源后
    /// 准备圈会画 N 道（顺序回合只有 1 道）。
    ///
    /// 回放原文（`EventName`/字段名照 `docs/07` §3.3）：
    /// ```text
    /// TurnModeInfo{"turn_mode":"SimultaneousTurns"}                      # tick 26675
    /// TurnInfo{"player_id":153654,"soldier_id":153655}                   # tick 26819
    /// TurnInfo{"player_id":153429,"soldier_id":153430}                   # tick 26819
    /// …（结算）…
    /// TurnInfo{"player_id":153654,"soldier_id":153656}                   # tick 27832
    /// TurnInfo{"player_id":153429,"soldier_id":153431}                   # tick 27832
    /// ```
    ///
    /// 同时支的两个 getter：soldiers = **每个玩家** `soldiers[cursor]`（`0x4629bc`）、
    /// players = 玩家表**全部键**（`0x46282c` 那条 collect）。
    #[test]
    fn simultaneous_turns_put_one_soldier_per_player_on_turn_and_move_them() {
        use crate::graphwar_turn_manager::TurnMode;

        fn sorted(mut v: Vec<u32>) -> Vec<u32> {
            v.sort_unstable();
            v
        }

        let tm = fresh_online_turn_manager();
        {
            let mut m = tm.borrow_mut();
            m.set_turn_mode(TurnMode::SimultaneousTurns);
            // 第 1 轮的两条 TurnInfo
            m.set_turn(153654, 153655);
            m.set_turn(153429, 153430);
        }
        {
            let m = tm.borrow();
            assert_eq!(
                sorted(m.get_current_turn_soldiers()),
                vec![153430, 153655],
                "同时支 ⇒ 两个玩家各一具都在回合内（0x4629bc）"
            );
            assert_eq!(
                sorted(m.get_current_turn_players()),
                vec![153429, 153654],
                "同时支 players = 玩家表全部键"
            );
            assert!(m.is_on_turn(153655) && m.is_on_turn(153430), "两具都在回合内 ⇒ 两道环");
            assert!(!m.is_on_turn(153656) && !m.is_on_turn(153431), "还没公告的那两具不在");
        }
        {
            // 第 2 轮：每个玩家的当前士兵换成第二具
            let mut m = tm.borrow_mut();
            m.set_turn(153654, 153656);
            m.set_turn(153429, 153431);
        }
        {
            let m = tm.borrow();
            assert_eq!(
                sorted(m.get_current_turn_soldiers()),
                vec![153431, 153656],
                "公告换人 ⇒ 每玩家的当前士兵跟着换（0x463bd2 游标 = 该士兵在表里的位置）"
            );
            assert!(m.is_on_turn(153656) && m.is_on_turn(153431), "换过来的两具在回合内");
            assert!(
                !m.is_on_turn(153655),
                "上一轮的 153655 已经不在（同一份回放的两轮对照）"
            );
        }
        {
            // 对照：**同一个局面拨回顺序回合** ⇒ 只剩当前玩家那一具
            let mut m = tm.borrow_mut();
            m.set_turn_mode(TurnMode::SequentialTurns);
        }
        let m = tm.borrow();
        assert_eq!(
            m.get_current_turn_soldiers().len(),
            1,
            "顺序支只返回一具（当前玩家 = 最后公告的那个）"
        );
        assert_eq!(m.get_current_turn_players(), vec![153429], "顺序支 players 只有当前玩家");
        assert!(
            m.is_on_turn(153431) && !m.is_on_turn(153656),
            "顺序支下另一名玩家的士兵不再在回合内 ⇒ 这就是「顺序 vs 同时」暴露的那个局面"
        );
    }
}

// ---------------------------------------------------------------------------
// GwShotFlow —— 弹道生命周期（`play_screen.gd` 那 6 个函数的"决定"部分）
// ---------------------------------------------------------------------------
//
// **不是原版的东西**：原版没有这个类；它是"把 `_begin_shot` / `_advance_presentation` /
// `_apply_kills_up_to` / `_on_shot_arrived` / `_finish_round` / `flush_shot` 的**判断**
// 挪到 Rust"之后留下的那台状态机外壳。逻辑本体在
// [`crate::graphwar_game_state_manager::ShotLifecycle`]（2026-11-26 按 `Location` 证据搬家的落点）。
//
// 视图层只剩三件事：递数据（`begin`）、递"画到第几个点"（`advance`）、执行事件。

/// 一发弹道的生命周期（原版 `handle_tick` + `execute_results` 的状态推进）。
///
/// ```text
/// var f := GwShotFlow.new()
/// f.begin(total_points, judged_kills, judged_stop, false)   # 开火
/// var events := f.advance(reveal)                           # 每帧
/// for e in events: ...                                      # 只按 kind 摆节点
/// var s := f.settle()                                       # {settled, turns_used}
/// f.reset()                                                 # 换局
/// ```
///
/// `kills` 的每一项（由播放屏的命中表给）：
/// `{kind: "soldier"/"target", point: int, index: int, target_id: int, pos: Vector2}`。
/// 返回的事件：
/// `{kind: "soldier_killed", point, index, pos}` /
/// `{kind: "target_killed", point, target_id, pos}` /
/// `{kind: "arrived", stop}`。
#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwShotFlow {
    base: Base<RefCounted>,
    flow: ShotLifecycle,
}

#[godot_api]
impl IRefCounted for GwShotFlow {
    fn init(base: Base<RefCounted>) -> Self {
        Self { base, flow: ShotLifecycle::new() }
    }
}

/// 从 Variant 取一个 `Vector2`（缺键/类型不对 ⇒ `(0.0, 0.0)`）。
fn vec2_of(v: Option<Variant>) -> (f64, f64) {
    match v {
        Some(v) => {
            let p = v.to::<Vector2>();
            (p.x as f64, p.y as f64)
        }
        None => (0.0, 0.0),
    }
}

/// `(f64, f64)` → `Vector2`（Godot 侧是 f32 构建，与手写层同样掉一遍精度）。
fn to_vec2(p: (f64, f64)) -> Vector2 {
    Vector2::new(p.0 as f32, p.1 as f32)
}

/// 一条命中记录 → [`PlannedKill`]（`kind` 缺省按 `soldier`）。
fn planned_kill_of(d: &VarDictionary) -> PlannedKill {
    let point = dict_int(d, "point", 0).max(0) as usize;
    let pos = vec2_of(d.get("pos"));
    let kind = d.get("kind").map(|v| v.to::<GString>().to_string()).unwrap_or_default();
    if kind == "target" {
        PlannedKill::target(point, dict_int(d, "target_id", -1), pos)
    } else {
        PlannedKill::soldier(point, dict_int(d, "index", -1), pos)
    }
}

/// 一张命中表 → [`PlannedKill`] 列表。
fn planned_kills_of(list: &VarArray) -> Vec<PlannedKill> {
    let mut out: Vec<PlannedKill> = Vec::new();
    for i in 0..list.len() {
        if let Some(v) = list.get(i) {
            out.push(planned_kill_of(&v.to::<VarDictionary>()));
        }
    }
    out
}

/// [`ShotEvent`] → GDScript 字典。
fn event_dict(e: &ShotEvent) -> VarDictionary {
    let mut d = VarDictionary::new();
    match e {
        ShotEvent::SoldierKilled { point, index, pos } => {
            d.set("kind", &GString::from("soldier_killed"));
            d.set("point", *point as i64);
            d.set("index", *index);
            d.set("pos", to_vec2(*pos));
        }
        ShotEvent::TargetKilled { point, target_id, pos } => {
            d.set("kind", &GString::from("target_killed"));
            d.set("point", *point as i64);
            d.set("target_id", *target_id);
            d.set("pos", to_vec2(*pos));
        }
        ShotEvent::Arrived { stop } => {
            d.set("kind", &GString::from("arrived"));
            d.set("stop", to_vec2(*stop));
        }
    }
    d
}

#[godot_api]
impl GwShotFlow {
    /// 换局：连回合数一起归零。
    #[func]
    fn reset(&mut self) {
        self.flow.reset();
    }

    /// 开一发。`already_settled = true` 用于压平模式（automation）与联机（本地不结算）。
    ///
    /// `kills` / `target_kills` 是**两张表**（士兵的与靶子的），与命中表同形。
    #[func]
    fn begin(
        &mut self,
        total_points: i64,
        kills: VarArray,
        target_kills: VarArray,
        stop: Vector2,
        already_settled: bool,
    ) {
        let mut planned = planned_kills_of(&kills);
        let targets = planned_kills_of(&target_kills);
        self.flow.begin(
            total_points.max(0) as usize,
            std::mem::take(&mut planned),
            targets,
            (stop.x as f64, stop.y as f64),
            already_settled,
        );
    }

    /// 推进到"画了 `reveal` 个点"，返回这一帧该执行的事件（顺序 = 弹道先后）。
    #[func]
    fn advance(&mut self, reveal: i64) -> VarArray {
        let reveal = if reveal < 0 { 0 } else { reveal as usize };
        let events = self.flow.advance(reveal);
        let mut out = VarArray::new();
        for e in &events {
            out.push(&event_dict(e));
        }
        out
    }

    /// 把在飞的那一发直接跑完（自检/诊断用）。
    #[func]
    fn flush(&mut self) -> VarArray {
        let events = self.flow.flush();
        let mut out = VarArray::new();
        for e in &events {
            out.push(&event_dict(e));
        }
        out
    }

    /// 把还没落地的命中全部落地，**不吐到达事件**（"一次结算一整批弹道"那条路：
    /// 同时回合攒齐 / 外部来弹。那一批里没有单条弹道在飞）。
    #[func]
    fn land_all(&mut self) -> VarArray {
        let events = self.flow.land_all();
        let mut out = VarArray::new();
        for e in &events {
            out.push(&event_dict(e));
        }
        out
    }

    /// 收一个回合。**同一发只收一次**（`{settled, turns_used}`）。
    #[func]
    fn settle(&mut self) -> VarDictionary {
        let o = self.flow.settle();
        let mut d = VarDictionary::new();
        d.set("settled", o.settled);
        d.set("turns_used", o.turns_used);
        d
    }

    /// 半路丢弃（换局 / 联机断线）。
    #[func]
    fn abort(&mut self) {
        self.flow.abort();
    }

    #[func]
    fn in_flight(&self) -> bool {
        self.flow.in_flight()
    }

    #[func]
    fn arrived(&self) -> bool {
        self.flow.arrived()
    }

    #[func]
    fn revealed(&self) -> i64 {
        self.flow.revealed() as i64
    }

    #[func]
    fn total_points(&self) -> i64 {
        self.flow.total_points() as i64
    }

    #[func]
    fn pending_kills(&self) -> i64 {
        self.flow.pending_soldiers() as i64
    }

    #[func]
    fn pending_targets(&self) -> i64 {
        self.flow.pending_targets() as i64
    }

    #[func]
    fn kills_landed(&self) -> i64 {
        self.flow.kills_landed()
    }

    #[func]
    fn targets_landed(&self) -> i64 {
        self.flow.targets_landed()
    }

    #[func]
    fn settled(&self) -> bool {
        self.flow.settled()
    }

    #[func]
    fn turns_used(&self) -> i64 {
        self.flow.turns_used()
    }

    /// 一次开火的**命中表**（原版 `SynchronizingResults`：服务端在开火那一刻就算完结果）。
    ///
    /// 这一格原来在 `.gd` 的 `_judge_shots()` 里 —— 它自己建实体表、自己调内核
    /// `hit_test`、再**用同一个判据重算一遍点序号**（`_first_point_within()` 的注释
    /// 写着"与内核判死是同一条规则…所以这里按同一个判据再算一次序号"）。
    /// 现在判定本体只走 [`crate::_scaffold::shot_settle::resolve_points_owned`]
    /// **一份**，它回的 `Hit{index, arc}` 就是"第几点打中的"，不需要第二次扫描。
    ///
    /// 与 `.gd` 旧实现的三处**语义对齐**（不是改写，是照原版指令）：
    ///
    /// 1. **射手按实体 id 排除**：`0x3c4452`（有弹道点的分支）/ `0x3c3e81`（空弹道分支）
    ///    比较的都是开火记录 `+0x18` 的射手 id；旧 `.gd` 用的是 `is_same()` 对象同一性
    ///    （界面侧没有实体 id，只能拿字典引用比）。这里改成传**士兵下标**当 id。
    /// 2. **死者不进表**：命中表是开火那一刻对着存活表算的（原版同样在 `SynchronizingResults`）。
    /// 3. **`stop` 取弹道实际停点**（撞障碍 = 撞击点，否则最后一点）—— 与 `docs/14` §12.1 一致。
    ///
    /// 入参形状（与 `.gd` 一一对应）：
    ///
    /// ```text
    /// shots       [{points: PackedVector2Array, shooter: int}]   # shooter = 士兵下标，-1 = 不排除
    /// soldiers    _soldiers 原表：[{pos: Vector2, alive: bool}, …]   # 下标 = 士兵下标
    /// target_rows GwTargetSet.entities()：[{pos, radius, target_id}, …]（只含活的）
    /// obstacles   _obstacles：[{pos: Vector2, size: float}, …]
    /// soldier_radius  GwCore.SOLDIER_HIT_RADIUS（PosInfo.radius 恒 0.5，docs/150 §Q1）
    /// ```
    ///
    /// 返回 `{kills, target_kills, stop, blocked, sources, note}`：
    /// `kills[i] = {kind:"soldier", index, point, pos}`、
    /// `target_kills[i] = {kind:"target", target_id, point, pos}`（都按 `point` 升序 = 弹道先后）。
    #[func]
    fn judge(
        &mut self,
        shots: VarArray,
        soldiers: VarArray,
        target_rows: VarArray,
        obstacles: VarArray,
        soldier_radius: f64,
    ) -> VarDictionary {
        // ① 掩膜只放**障碍**（`docs/30` §2：把士兵画进掩膜会让弹道错误地停在士兵处）。
        let mut mask = crate::_scaffold::plane::empty_mask();
        for i in 0..obstacles.len() {
            let Some(v) = obstacles.get(i) else { continue };
            let o = v.to::<VarDictionary>();
            let (x, y) = vec2_of(o.get("pos"));
            let size = o.get("size").map(|v| v.to::<f64>()).unwrap_or(0.0);
            crate::_scaffold::plane::rasterize(&mut mask, x, y, size, 0x00);
        }

        // ② 参评实体表：士兵（id = **士兵下标**）+ 靶子（id = TARGET_ID_BASE + target_id）。
        let mut targets: Vec<Target> = Vec::new();
        let mut soldier_pos: Vec<(f64, f64)> = vec![(0.0, 0.0); soldiers.len()];
        for i in 0..soldiers.len() {
            let Some(v) = soldiers.get(i) else { continue };
            let s = v.to::<VarDictionary>();
            let pos = vec2_of(s.get("pos"));
            soldier_pos[i] = pos;
            if !s.get("alive").map(|v| v.to::<bool>()).unwrap_or(false) {
                continue; // 死者不进表（③ 命中表对着**开火那一刻**的存活表算）
            }
            targets.push(Target { id: i as i64, x: pos.0, y: pos.1, radius: soldier_radius });
        }
        let mut target_pos: Vec<(i64, (f64, f64))> = Vec::new();
        for i in 0..target_rows.len() {
            let Some(v) = target_rows.get(i) else { continue };
            let t = v.to::<VarDictionary>();
            let pos = vec2_of(t.get("pos"));
            let radius = t.get("radius").map(|v| v.to::<f64>()).unwrap_or(soldier_radius);
            let tid = dict_int(&t, "target_id", -1);
            if tid < 0 {
                continue;
            }
            target_pos.push((tid, pos));
            targets.push(Target { id: TARGET_ID_BASE + tid, x: pos.0, y: pos.1, radius });
        }

        // ③ 逐发判定。停点/拦下是**跨发**累计的（同时回合的整批结算要合并成一份）。
        let mut kills: Vec<(usize, i64, (f64, f64))> = Vec::new();
        let mut target_kills: Vec<(usize, i64, (f64, f64))> = Vec::new();
        let mut stop = (0.0f64, 0.0f64);
        let mut blocked = false;
        let mut judged: i64 = 0;
        for i in 0..shots.len() {
            let Some(v) = shots.get(i) else { continue };
            let sh = v.to::<VarDictionary>();
            let points: Vec<(f64, f64)> = match sh.get("points") {
                Some(p) => p
                    .to::<PackedVector2Array>()
                    .as_slice()
                    .iter()
                    .map(|p| (p.x as f64, p.y as f64))
                    .collect(),
                None => Vec::new(),
            };
            if points.is_empty() {
                continue; // 没有弹道点 ⇒ 这一发不参与（旧 `.gd` 同一个 `continue`）
            }
            let shooter = dict_int(&sh, "shooter", -1);
            let owner = if shooter >= 0 { Some(shooter) } else { None };
            // ↓ 判定本体：与 `_scaffold::shot_settle::resolve`（以及内核
            //   `hit_test`）**同一个函数**，这里没有第二份实现。
            let out = resolve_points_owned(&mask, &targets, &points, owner);
            judged += 1;
            blocked = blocked || out.blocked;
            stop = out.stop;
            // `hits` 的顺序 = 弹道经过的先后（`Hit.arc` 递增）；`index` = 第几点打中的。
            for h in &out.hits {
                if h.id >= TARGET_ID_BASE {
                    let tid = h.id - TARGET_ID_BASE;
                    let pos = target_pos
                        .iter()
                        .find(|(t, _)| *t == tid)
                        .map(|(_, p)| *p)
                        .unwrap_or((0.0, 0.0));
                    target_kills.push((h.index, tid, pos));
                } else {
                    let pos = soldier_pos.get(h.id as usize).copied().unwrap_or((0.0, 0.0));
                    kills.push((h.index, h.id, pos));
                }
            }
        }
        // 按**弹道点序号**升序（多个死者时先被打到的先落；`docs/65` §1 的 tick 语义）。
        kills.sort_by_key(|k| k.0);
        target_kills.sort_by_key(|k| k.0);

        let mut kill_rows = VarArray::new();
        for (point, index, pos) in &kills {
            let mut d = VarDictionary::new();
            d.set("kind", &GString::from("soldier"));
            d.set("index", *index);
            d.set("point", *point as i64);
            d.set("pos", to_vec2(*pos));
            kill_rows.push(&d);
        }
        let mut target_rows_out = VarArray::new();
        for (point, tid, pos) in &target_kills {
            let mut d = VarDictionary::new();
            d.set("kind", &GString::from("target"));
            d.set("target_id", *tid);
            d.set("point", *point as i64);
            d.set("pos", to_vec2(*pos));
            target_rows_out.push(&d);
        }
        let mut out = VarDictionary::new();
        out.set("kills", &kill_rows);
        out.set("target_kills", &target_rows_out);
        out.set("stop", to_vec2(stop));
        out.set("blocked", blocked);
        // `sources` / `note` 只是状态行（`_status_label.visible = false`，自检读）的措辞，
        // 不参与任何分支；旧 `.gd` 从 `GwCore.hit_test` 拿的那两个键在 gdext 版里
        // 其实不存在（`HIT_KEYS` 只有 ok/hits/hit_points/first_hit/stop/blocked/error），
        // 一直是 `"<null>"`。这里给一个真实的来源名。
        let mut sources = VarArray::new();
        for _ in 0..judged {
            sources.push(&GString::from("resolve_points_owned"));
        }
        out.set("sources", &sources);
        out.set("note", &GString::from(""));
        out
    }

    /// 只读快照（自检/诊断）。
    #[func]
    fn snapshot(&self) -> VarDictionary {
        let s = self.flow.snapshot();
        let mut d = VarDictionary::new();
        d.set("in_flight", s.in_flight);
        d.set("revealed", s.revealed as i64);
        d.set("total_points", s.total_points as i64);
        d.set("pending", s.pending as i64);
        d.set("kills_landed", s.kills_landed);
        d.set("targets_landed", s.targets_landed);
        d.set("settled", s.settled);
        d.set("turns_used", s.turns_used);
        d
    }
}

// ---------------------------------------------------------------------------
// GwTurnState —— 对局**状态机本体**（8 个 `GameState` + `turnstate::next_state`）
// ---------------------------------------------------------------------------
//
// **不是原版的东西**：原版没有这个类 —— 那台状态机是
// `graphwar_game_state_manager` 里的一个**字节** `[self+0x120]`（`set_state` = `0x4780cc`），
// 8 个变体的名字与判别值在 `.data.rel.ro 0x9586d0`–`0x958740` 那张表里。
// 本类只是把那**一个字节 + 那张迁移表**抬到 GDScript 能问的地方。
//
// 逻辑本体在 [`crate::_scaffold::turnstate`]（`GameState` / `TurnEvent` / `next_state`），
// 本文件**没有**第二份迁移表。

/// 对局状态机（原版 `GraphwarGameState`，8 个变体）。
///
/// ```text
/// var st := GwTurnState.new()          # 初始 = Setup（原版 `[+0x120]` 的新局值）
/// st.apply("game_started")             # Setup -> WaitingForFunctions
/// st.can_fire()                        # 只有 WaitingForFunctions 才是 true
/// st.apply("fire")                     # -> CalculatingResults
/// st.apply("results_computed")         # -> SynchronizingResults
/// st.apply("activate")                 # -> ExecutingResults
/// st.apply("turn_ended")               # -> WaitingForFunctions
/// st.apply("game_ended")               # -> EndingGame（**只从 ExecutingResults** 出发）
/// st.state()                           # 状态名（与协议里的 `GameStateInfo` 同名）
/// st.state_byte()                      # 判别值（写进 `[+0x120]` 的那个字节）
/// st.reset()                           # 换局 / 退出：**无条件**回 Setup
/// ```
///
/// `apply()` 在"该事件在当前状态下无意义"时返回空串并**不改状态**
/// （= 原版 `next_state` 的 `None`；`set_state` 不会被调 ⇒ 字节不动）。
#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwTurnState {
    base: Base<RefCounted>,
    state: GameState,
}

#[godot_api]
impl IRefCounted for GwTurnState {
    fn init(base: Base<RefCounted>) -> Self {
        // 原版新局的状态字节是 `Setup`（1）：`0x475bac` 那条 `mov BYTE [self+0x120], 6` 是
        // 收场（`EndingGame`），开局则由 `root_node` 那侧写 —— 本类取 `turnstate` 表的起点。
        Self { base, state: GameState::Setup }
    }
}

/// GDScript 侧的事件名 → [`TurnEvent`]（名字与 `docs/14` §2 的状态图一一对应）。
///
/// `pub(crate)` 只为单测能直接验这张表；`#[func]` 走字符串入口。
fn parse_turn_event(name: &str) -> Option<TurnEvent> {
    Some(match name {
        "fire" => TurnEvent::Fire,
        "results_computed" => TurnEvent::ResultsComputed,
        "activate" => TurnEvent::Activate,
        "turn_ended" => TurnEvent::TurnEnded,
        "game_ended" => TurnEvent::GameEnded,
        "game_started" => TurnEvent::GameStarted,
        "reset" => TurnEvent::Reset,
        _ => return None,
    })
}

#[godot_api]
impl GwTurnState {
    /// 当前状态名（= 协议 `GameStateInfo` 里的字符串，`turnstate::GameState::as_str`）。
    #[func]
    fn state(&self) -> GString {
        GString::from(self.state.as_str())
    }

    /// 判别值（写进 `[+0x120]` 的那个字节；`turnstate::GameState::index`）。
    #[func]
    fn state_byte(&self) -> i64 {
        self.state.index() as i64
    }

    /// 施加一个事件。返回**新**状态名；空串 = 该事件在当下无意义（状态没变）。
    #[func]
    fn apply(&mut self, event: GString) -> GString {
        let Some(ev) = parse_turn_event(&event.to_string()) else {
            return GString::new();
        };
        match crate::_scaffold::turnstate::next_state(self.state, ev) {
            Some(next) => {
                self.state = next;
                GString::from(next.as_str())
            }
            None => GString::new(),
        }
    }

    /// 现在能不能开火 = `state == WaitingForFunctions`。
    ///
    /// 依据：`turnstate::next_state` 里 `Fire` **只**从 `WaitingForFunctions` 出发；
    /// 同一个字节也是 `handle_tick` 超时判据的第一项（`0x470989` 的
    /// `cmp BYTE [self+0x120], 2`）—— 两处读的是**同一格**。
    #[func]
    fn can_fire(&self) -> bool {
        self.state == GameState::WaitingForFunctions
    }

    /// 是不是开局态（`Setup`）。
    #[func]
    fn is_setup(&self) -> bool {
        self.state == GameState::Setup
    }

    /// 是不是收场态（`EndingGame`）。
    #[func]
    fn is_ending(&self) -> bool {
        self.state == GameState::EndingGame
    }

    /// 换局 / 退出对局：**无条件**回 `Setup`。
    ///
    /// 与 `apply("reset")` 的区别：迁移表里 `Reset` 只从 `EndingGame` 出发（表里那条），
    /// 而本屏"中途退出对局"（`end_match()`）可能不在 `EndingGame` ⇒ 这是**我方**的
    /// 清场入口，不假装它是一条原版迁移。
    #[func]
    fn reset(&mut self) {
        self.state = GameState::Setup;
    }

    /// 只读快照（自检/诊断）。
    #[func]
    fn snapshot(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        d.set("state", &GString::from(self.state.as_str()));
        d.set("state_byte", self.state.index() as i64);
        d.set("can_fire", self.can_fire());
        d
    }
}

// ---------------------------------------------------------------------------
// GwTurnClock —— 回合时钟（超时谓词的流程部分，`0x470989`）
// ---------------------------------------------------------------------------
//
// **不是原版的东西**：原版这圈流程在 `graphwar_game_state_manager::handle_tick`
// （`0x470840`）里，没有单独的类。本类只把"回合开始 → 截止 tick → 动作"这一段
// 与 [`crate::_scaffold::turnstate::should_auto_fire`] 的谓词接起来。

/// 回合时钟（tick 制，60 Hz）。
///
/// ```text
/// var c := GwTurnClock.new()
/// c.set_time_mode(state.time_mode)   # 0..5，与 GwModes.TimeMode 同一套判别值
/// c.restart()                        # 回合开始
/// c.advance(delta)                   # 每帧
/// c.decide(in_flight, running)       # "auto_fire" / "nothing"
/// c.seconds_left()                   # 倒计时（-1.0 = 无限时档）
/// ```
#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwTurnClock {
    base: Base<RefCounted>,
    clock: TurnClock,
}

#[godot_api]
impl IRefCounted for GwTurnClock {
    fn init(base: Base<RefCounted>) -> Self {
        Self { base, clock: TurnClock::default() }
    }
}

#[godot_api]
impl GwTurnClock {
    /// 换时间档（`0 = Timer30s … 4 = Timer5m, 5 = TimerInf`），并**重置回合**。
    #[func]
    fn set_time_mode(&mut self, time_mode: i64) {
        self.clock.set_time_mode(if (0..=5).contains(&time_mode) { time_mode as u8 } else { 5 });
    }

    /// 回合开始：计时归零、超时闩清零。
    #[func]
    fn restart(&mut self) {
        self.clock.restart();
    }

    /// 推进时钟（按秒），返回本回合已过 tick。
    #[func]
    fn advance(&mut self, seconds: f64) -> i64 {
        self.clock.advance(seconds)
    }

    /// 判"现在该不该自动开火"（三个合取项，见 `TurnClock::decide`）。
    /// 返回 `"auto_fire"` 或 `"nothing"`。
    #[func]
    fn decide(&mut self, in_flight: bool, running: bool) -> GString {
        match self.clock.decide(in_flight, running) {
            TurnAction::AutoFire => GString::from("auto_fire"),
            TurnAction::Nothing => GString::from("nothing"),
        }
    }

    /// 倒计时剩几秒；`-1.0` = 无限时档（原版标签是空白）。
    #[func]
    fn seconds_left(&self) -> f64 {
        self.clock.seconds_left().unwrap_or(-1.0)
    }

    /// 这一档有没有截止时刻。
    #[func]
    fn has_deadline(&self) -> bool {
        self.clock.turn_duration_ticks().is_some()
    }

    /// 本回合的时长（tick）；`-1` = 没有截止。
    #[func]
    fn duration_ticks(&self) -> i64 {
        self.clock.turn_duration_ticks().unwrap_or(-1)
    }

    #[func]
    fn elapsed_ticks(&self) -> i64 {
        self.clock.elapsed_ticks()
    }

    #[func]
    fn auto_fired_total(&self) -> i64 {
        self.clock.auto_fired_total()
    }

    /// 只读快照（自检/诊断）。
    #[func]
    fn snapshot(&self) -> VarDictionary {
        let s = self.clock.snapshot();
        let mut d = VarDictionary::new();
        d.set("time_mode", s.time_mode as i64);
        d.set("duration_ticks", s.duration_ticks.unwrap_or(-1));
        d.set("elapsed_ticks", s.elapsed_ticks);
        d.set("seconds_left", s.seconds_left.unwrap_or(-1.0));
        d.set("auto_fired", s.auto_fired);
        d.set("auto_fired_total", s.auto_fired_total);
        d
    }
}

// ---------------------------------------------------------------------------
// GwBotTurn —— AI 回合闸门（**我方自定**）
// ---------------------------------------------------------------------------
//
// ⚠️ 原版是 `aigen` 进化器，"AI 什么时候开火"**没有观测**（`docs/16` §52.6 #3）。
// 搬到 Rust 的理由是"判据只能有一份"，不是"更像原版"。逻辑本体在
// [`crate::graphwar_play_screen_control::BotTurn`]。

/// AI 的思考闸门 + 一发**自定**的瞄准函数。
#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwBotTurn {
    base: Base<RefCounted>,
    bot: BotTurn,
}

#[godot_api]
impl IRefCounted for GwBotTurn {
    fn init(base: Base<RefCounted>) -> Self {
        Self { base, bot: BotTurn::default() }
    }
}

#[godot_api]
impl GwBotTurn {
    /// 配思考时长（**自定**值；旧 `.gd` 是 0.6 s）。
    #[func]
    fn configure(&mut self, think_seconds: f64) {
        self.bot = BotTurn::new(think_seconds);
    }

    /// 轮到 AI：起倒计时。
    #[func]
    fn arm(&mut self) {
        self.bot.arm();
    }

    /// 离开 AI 的回合 / 停局：取消倒计时。
    #[func]
    fn disarm(&mut self) {
        self.bot.disarm();
    }

    #[func]
    fn armed(&self) -> bool {
        self.bot.armed()
    }

    #[func]
    fn think_left(&self) -> f64 {
        self.bot.think_left()
    }

    #[func]
    fn think_seconds(&self) -> f64 {
        self.bot.think_seconds()
    }

    /// 推进一帧；返回"现在该让它开火了"。
    #[func]
    fn tick(&mut self, delta: f64, can_fire: bool) -> bool {
        self.bot.tick(delta, can_fire)
    }

    /// 一发**自定**的函数串（一条过射手、指向最近敌人的直线）。
    ///
    /// `others` = 按士兵下标顺序的 `[{x, y, team, alive}, …]`。
    #[func]
    fn aim_expression(&self, shooter: Vector2, team: i64, others: VarArray) -> GString {
        let mut list: Vec<(f64, f64, i64, bool)> = Vec::new();
        for i in 0..others.len() {
            let Some(v) = others.get(i) else { continue };
            let d = v.to::<VarDictionary>();
            list.push((
                d.get("x").map(|v| v.to::<f64>()).unwrap_or(0.0),
                d.get("y").map(|v| v.to::<f64>()).unwrap_or(0.0),
                dict_int(&d, "team", -1),
                d.get("alive").map(|v| v.to::<bool>()).unwrap_or(false),
            ));
        }
        let expr =
            crate::graphwar_play_screen_control::bot_aim_expression(
                (shooter.x as f64, shooter.y as f64, team),
                &list,
            );
        GString::from(expr.as_str())
    }
}

// ---------------------------------------------------------------------------
// GwTargetSet —— 靶子集合（退役 client/src/game/target_set.gd，由 Rust 持有）
// ---------------------------------------------------------------------------

/// 一局里的靶子集合：位置、存活位与回合末部分命中全量复原计划。
#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwTargetSet {
    base: Base<RefCounted>,
    manager: GraphwarTargetManager,
    positions: Vec<Vector2>,
    alive: Vec<bool>,
    hit_radius: f64,
}

#[godot_api]
impl IRefCounted for GwTargetSet {
    fn init(base: Base<RefCounted>) -> Self {
        Self {
            base,
            manager: GraphwarTargetManager::default(),
            positions: Vec::new(),
            alive: Vec::new(),
            hit_radius: 0.5,
        }
    }
}

#[godot_api]
impl GwTargetSet {
    /// 靶子所属队伍号（Team2 = 1）。
    #[func]
    fn team(&self) -> i64 {
        TARGET_TEAM
    }

    /// 靶子默认致死半径（棋盘单位 0.5）。
    #[func]
    fn hit_radius(&self) -> f64 {
        self.hit_radius
    }

    /// 装入本局靶子位置表（数组下标即靶子编号），全部初始化为存活。
    #[func]
    fn setup(&mut self, positions: VarArray) {
        self.manager = GraphwarTargetManager::default();
        self.positions.clear();
        self.alive.clear();
        for i in 0..positions.len() {
            let Some(v) = positions.get(i) else { continue };
            let pos = v.try_to::<Vector2>().unwrap_or(Vector2::ZERO);
            self.manager.add_target(i as u32);
            self.positions.push(pos);
            self.alive.push(true);
        }
    }

    /// 靶子总数。
    #[func]
    fn total(&self) -> i64 {
        self.positions.len() as i64
    }

    /// 当前存活靶子数。
    #[func]
    fn alive_count(&self) -> i64 {
        self.alive.iter().filter(|&&a| a).count() as i64
    }

    /// 当前已摧毁靶子数。
    #[func]
    fn destroyed_count(&self) -> i64 {
        self.total() - self.alive_count()
    }

    /// 指定下标靶子是否存活。
    #[func]
    fn is_alive(&self, id: i64) -> bool {
        usize::try_from(id)
            .ok()
            .and_then(|idx| self.alive.get(idx).copied())
            .unwrap_or(false)
    }

    /// 全部靶子是否均已被清除。
    #[func]
    fn is_cleared(&self) -> bool {
        self.alive_count() == 0
    }

    /// 返回所有存活靶子的位置数组。
    #[func]
    fn alive_positions(&self) -> VarArray {
        let mut out = VarArray::new();
        for (pos, &alive) in self.positions.iter().zip(self.alive.iter()) {
            if alive {
                out.push(&pos.to_variant());
            }
        }
        out
    }

    /// 返回供碰撞检测使用的存活靶子实体列表。
    #[func]
    fn entities(&self) -> VarArray {
        let mut out = VarArray::new();
        for (idx, (pos, &alive)) in self.positions.iter().zip(self.alive.iter()).enumerate() {
            if alive {
                let mut d = VarDictionary::new();
                d.set("pos", *pos);
                d.set("radius", self.hit_radius);
                d.set("target_id", idx as i64);
                out.push(&d.to_variant());
            }
        }
        out
    }

    /// 标记指定靶子被摧毁（幂等，仅首次由活转死返回 true）。
    #[func]
    fn destroy(&mut self, id: i64) -> bool {
        let Ok(idx) = usize::try_from(id) else {
            return false;
        };
        let Some(slot) = self.alive.get_mut(idx) else {
            return false;
        };
        if !*slot {
            return false;
        }
        *slot = false;
        true
    }

    /// 将指定编号的已摧毁靶子翻回存活态，返回实际复原的编号列表。
    #[func]
    fn restore(&mut self, ids: VarArray) -> VarArray {
        let mut back = VarArray::new();
        for i in 0..ids.len() {
            let Some(v) = ids.get(i) else { continue };
            let id = v.to::<i64>();
            let Ok(idx) = usize::try_from(id) else {
                continue;
            };
            if let Some(slot) = self.alive.get_mut(idx) {
                if !*slot {
                    *slot = true;
                    back.push(&id.to_variant());
                }
            }
        }
        back
    }

    /// 单发结算计划：未打完且本发有命中时返回全部已摧毁靶子编号以便复原。
    #[func]
    fn settle_shot(&self, destroyed_this_shot: VarArray) -> VarDictionary {
        let mut out = VarDictionary::new();
        if self.total() == 0 {
            let empty = VarArray::new();
            out.set("reset", false);
            out.set("ids", &empty);
            out.set("reason", &GString::from("no_targets"));
            return out;
        }
        if destroyed_this_shot.is_empty() {
            let empty = VarArray::new();
            out.set("reset", false);
            out.set("ids", &empty);
            out.set("reason", &GString::from("nothing_destroyed"));
            return out;
        }
        if self.is_cleared() {
            let empty = VarArray::new();
            out.set("reset", false);
            out.set("ids", &empty);
            out.set("reason", &GString::from("all_destroyed"));
            return out;
        }
        let mut ids = VarArray::new();
        for (idx, &alive) in self.alive.iter().enumerate() {
            if !alive {
                ids.push(&(idx as i64).to_variant());
            }
        }
        out.set("reset", true);
        out.set("ids", &ids);
        out.set("reason", &GString::from("partial"));
        out
    }

    /// 返回靶子集合只读诊断快照。
    #[func]
    fn snapshot(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        let positions = self.alive_positions();
        d.set("total", self.total());
        d.set("alive", self.alive_count());
        d.set("destroyed", self.destroyed_count());
        d.set("radius", self.hit_radius);
        d.set("positions", &positions);
        d
    }
}
