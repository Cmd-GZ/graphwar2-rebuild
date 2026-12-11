//! 把已有零件装配成一个**能跑完整一局的服务端**。
//!
//! 装配顺序（每一步都有对应的真实报文依据）：
//!
//! ```text
//! NewConnectionRequest  -> 状态同步 7 条            (docs/33)
//! GameStartRequest      -> 生成关卡 + 士兵/位置/生命 + WaitingForFunctions
//! FunctionUpdateRequest -> 记录该玩家的函数
//! FunctionFireRequest   -> begin_turn -> fire(8 条) -> tick(到期销毁) -> end_turn
//!                       -> 某队全灭则 EndingGame    (docs/45)
//! ```
//!
//! ## 回合推进：走轮转，不再由这里的玩家表直接挑人（`docs/117`）
//!
//! 2026-11 之前，谁开火是本文件自己算的（`alive[turn % alive.len()]`），
//! 而 `src/graphwar_turn_manager.rs` 的三态轮转与 `src/graphwar_function_evolutionator.rs` 的按士兵进化**没有调用点**。
//! 现在每个回合开始都走 [`Match::begin_next_turn`]：
//!
//! ```text
//! ① TurnManager::begin_turn  -> TurnDecision（Some(id) / Some(0) / None）
//! ② 只为判出的 soldier_id 跑 SoldierEvolver::evolve_soldier（25 s 预算，仅电脑玩家）
//! ③ broadcast() == Some((p, s)) 才发报文 —— 这就是"Some(0) 仍发 / None 不发"的开关
//! ④ 进化过 ⇒ 同一条 `begin_next_turn` 里多一条 `FunctionInfo`（AI 说话，`docs/127`）
//! ```
//!
//! ## 电脑玩家的函数由服务端 AI 决定（`docs/127` §5）
//!
//! 真游戏里机器人也是一个**客户端**：它算完把函数交上来（`FunctionUpdateRequest`），
//! 再 `FunctionFireRequest`（原始抓包 `docs/127` §2 的 fd15 帧 36/60 就是机器人这么发的）。
//! 本仓库里机器人住在服务端，所以这两处都改读 [`Match::ai_function_text`]：
//!
//! * `FunctionUpdateRequest` 的回执（提交时的 `FunctionInfo{corrected_function: null}`）；
//! * `FunctionFireRequest` 的开火函数（修正版的 `FunctionInfo` 由 `Match::fire` 发）。
//!
//! 客户端对机器人交上来的文本**不生效**（它是重建版的测试客户端，只会发 `"0.00"`）。
//!
//! **玩家出场顺序仍然由调用方给**（`docs/47`：真游戏来自 HashMap 迭代序，不可复现）：
//! [`Config::player_order`]；留空时用"玩家/士兵的构造顺序"，这是**重建版自有规则**，
//! 已在 `docs/117` §5 声明，不是复原结论。
//!
//! 未实现/简化，均在 `docs/62` 写明：颜色分配、真实玩家加入流程、
//! 客户端 `TickRequest` 节拍（这里由服务端自己推进）。

use crate::graphwar_function_evolutionator::VarMode;
use crate::game::{AiConfig, GraphwarGameStateManager, Match, PopScope, TurnStart};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_game_state_manager::ManagerBytes;
use crate::graphwar_level_generator;
use crate::graphwar_mode_manager::GraphwarModeManager;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::_scaffold::protocol::{parse_message, Frame, RawMessage};
use crate::_scaffold::rng::ChaCha12;
use crate::server::{on_new_connection, on_tick_request, RoomState};
use crate::graphwar_shot_calculator::settle::Target;
use crate::graphwar_turn_manager::{SkipReason, Team, TurnManager};
use crate::turnstate::GameState;

use std::cell::RefCell;
use std::io::{Read, Write};
use std::net::{IpAddr, SocketAddr, TcpListener, TcpStream};
use std::rc::Rc;
use std::str::FromStr;
use std::sync::{mpsc, Arc, Mutex};
use std::time::Instant;

/// 服务端可调项。
pub struct Config {
    pub addr: String,
    pub room_name: String,
    pub time_mode: String,
    pub seed: [u8; 32],
    /// 每队士兵数
    pub per_team: usize,
    /// 玩家出场顺序。**必须由调用方给**（`docs/47`：真游戏是 HashMap 迭代序，
    /// 不可确定性复现）。留空 ⇒ 用玩家表的**构造顺序**（重建版自有规则，`docs/117` §5）。
    pub player_order: Vec<i64>,
    /// 哪些玩家是**电脑玩家**（只有它们的回合跑 AI 进化）。默认空 = 没有电脑玩家：
    /// 本 harness 的对面是一个人类测试客户端。
    pub bot_players: Vec<i64>,
    /// 电脑玩家难度档 1..=6（`docs/67` 的六档参数）。**默认 1 是重建版取值**：
    /// `RoomState` 没有难度字段（`docs/117` §6）。
    pub ai_level: u8,
    /// AI 变量模式（`docs/94`）。**不**从 `room.function_mode` 推导（没有证据）。
    pub ai_mode: VarMode,
    /// 每回合进化的墙钟预算：`Some(25 s)` = 真游戏（`0x51b7cf`，`docs/93`）；
    /// `None` = 不限时（测试用来保证可复现）。
    pub ai_budget_secs: Option<f64>,
    /// 进化种群的归属（`docs/98` §6-A **未定**，见 [`PopScope`]）。
    pub ai_pop_scope: PopScope,
    /// 回合模式：`"SequentialTurns"`（默认，一回合一人一发）或
    /// `"SimultaneousTurns"`（一回合每个存活玩家各一发、一次结算一次广播，`docs/141`）。
    pub turn_mode: String,
    /// 同时回合制的**收集截止**（tick）。`None` = 不超时，只等"所有公告玩家都交了"。
    ///
    /// ⚠️ **真值未知**：`EndOfTurnInfo.end_of_turn_tick` 在真回放里恒为 0
    /// （`1793884702` 每回合都是 `{"end_of_turn_tick":0}`），而 60Hz tick 在回合开始时就
    /// 已上万 —— 那个字段**不能**当截止用。真游戏靠什么超时（墙钟？tick？根本不超时）
    /// 没有证据，这里只提供旋钮，不猜数值。
    pub sim_turn_timeout_ticks: Option<i64>,
}

impl Default for Config {
    fn default() -> Self {
        Config {
            addr: "127.0.0.1:0".into(),
            room_name: "Graphwar Game".into(),
            time_mode: "Timer1m".into(),
            seed: crate::_scaffold::rng::seed_from_os(),
            per_team: 2,
            player_order: Vec::new(),
            bot_players: Vec::new(),
            ai_level: 1,
            ai_mode: VarMode::Normal,
            // 25 s 上限**默认就接上**（此前 `evolve()` 传 `None`，上限实际没生效）。
            ai_budget_secs: Some(crate::graphwar_function_evolutionator::GAME_TIME_BUDGET_SECS),
            ai_pop_scope: PopScope::default(),
            turn_mode: "SequentialTurns".into(),
            sim_turn_timeout_ticks: None,
        }
    }
}

/// 本 harness 里**第一条连接**（= 那个真实客户端）拿到的 `player_id`。
///
/// 两处共用它，所以不可能出现"`PlayerInfo` 说 229、开局那批 `SoldierInfo` 说别的"：
/// * 开局造玩家槽时：`FIRST_PLAYER_ID + t`（`t` = 队伍下标，`docs/117`）；
/// * 收到 `NewPlayerRequest` 回 `PlayerInfo` 时（`docs/139` §4）。
///
/// 这是**重建版自有规则**（真游戏由服务端的玩家表分配，顺序不可复现，`docs/47`）；
/// 本 harness 只有一条连接，所以它就是第一个玩家槽。没有玩家槽的极端配置
/// （`per_team = 0`）下这条 `PlayerInfo` 指向一个不存在的玩家 —— 客户端会看到空战场，
/// 不会崩（`docs/139` §5 记为已知边界）。
pub const FIRST_PLAYER_ID: i64 = 229;

/// 一名士兵的**局面**（坐标 / 当前函数）。
///
/// 注意它**不持有**队伍：朝向由 `TurnManager::flip_for`（= 队伍，`docs/105`）给，
/// 队伍登记在 `Match::register_player` 那一侧，这里再存一份就是第二个真相源。
struct PlayerState {
    player_id: i64,
    soldier_id: i64,
    x: f64,
    y: f64,
    function: String,
}

// ---------------------------------------------------------------------------
// 回合观测日志（**不进协议**）
// ---------------------------------------------------------------------------

/// 一条"轮到谁"的记录。
///
/// 为什么需要它：AI 的产物在 2026-11 之前**一条都上不了线**（`token → 文本` 没实现），
/// 那时这条记录是"AI 真的为这个士兵跑过"的唯一可观测痕迹。现在 AI 的函数已经进了
/// 报文（`docs/127`），日志的价值变成**把"该发什么"和"发了什么"对上**：
/// `function_text` / `corrected` 与同一回合报文里的两条 `FunctionInfo` 逐字符相同
/// （端到端测试就是这么比的）。它**不进协议**。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TurnRecord {
    /// 本回合轮到哪个玩家。
    pub player_id: i64,
    /// 广播出去的 `soldier_id`。`None` = 本回合**没发** `TurnInfo`（被跳过）；
    /// `Some(0)` = 发了 `TurnInfo{p, 0}`（全灭）。
    pub soldier_id: Option<i64>,
    /// 没发的理由（只有 `soldier_id == None` 时有意义）。
    pub skip_reason: Option<SkipReason>,
    /// 本回合的开火方向（`docs/105`：由队伍决定）。
    pub flip: Option<bool>,
    /// AI 是否**真的**为这个士兵跑了一次进化。
    pub evolved: bool,
    /// 进化后写进该士兵槽的 token 数（没进化 = 0）。
    pub function_tokens: usize,
    /// AI 这一回合说出的**函数文本**（`math_function::to_text`，`0x4ec160`）。没进化 = `None`。
    ///
    /// 它必须与 `begin_next_turn` 那条 `FunctionInfo.function` 逐字符相同。
    pub function_text: Option<String>,
    /// 同一回合的**修正后**文本（`f(x) ± c`，三位小数）。它必须与开火那一刻
    /// `Match::fire` 发的那条 `FunctionInfo.corrected_function` 逐字符相同。
    pub corrected: Option<String>,
}

impl TurnRecord {
    fn from_start(m: &Match, player_id: i64, st: &TurnStart) -> Self {
        let announced = st.decision.broadcast();
        // AI 说话的唯一来源：本回合进化的 token（= 写进槽的那份）。
        let function_text = st.evolution.as_ref().map(|e| crate::math_function::to_text(&e.tokens));
        // 修正后的文本用**射手自己的位置与朝向**算，与 `Match::fire` 同一口径。
        let corrected = match (function_text.as_deref(), announced) {
            (Some(text), Some((_, sid))) => m
                .soldiers
                .iter()
                .find(|t| t.id == sid)
                .map(|t| crate::graphwar_shot_calculator::corrected_text(text, t.x, t.y, st.decision.flip().unwrap_or(false))),
            _ => None,
        };
        TurnRecord {
            player_id,
            soldier_id: announced.map(|(_, s)| s),
            skip_reason: st.decision.skip_reason(),
            flip: st.decision.flip(),
            evolved: st.evolution.is_some(),
            function_tokens: st.evolution.as_ref().map(|e| e.tokens.len()).unwrap_or(0),
            function_text,
            corrected,
        }
    }
}

/// 一局的回合日志。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct TurnLog {
    pub records: Vec<TurnRecord>,
}

impl TurnLog {
    /// 真的广播出去的 `(player_id, soldier_id)` 序列（`soldier_id` 可能是 0）。
    pub fn announced(&self) -> impl Iterator<Item = (i64, i64)> + '_ {
        self.records.iter().filter_map(|r| r.soldier_id.map(|s| (r.player_id, s)))
    }

    /// 只为这些士兵跑过进化（顺序即发生顺序，可能有重复——同一士兵第二次轮到会重算）。
    pub fn evolved_soldiers(&self) -> Vec<i64> {
        self.records.iter().filter(|r| r.evolved).filter_map(|r| r.soldier_id).collect()
    }
}

/// 跑一局：接受一个客户端并服务到结束。
///
/// 返回实际监听的地址（`addr` 用 `:0` 时由系统分配）。
///
/// ## 关卡种子的**测试旋钮**（`docs/139` §6.4）
///
/// 默认关卡种子来自 `seed_from_os()`（`Config::default`），所以**每局障碍布局都不同**。
/// 对"用真服务端跑端到端"的自检来说这是骰子：偶发的一局里障碍会压住射手
/// （开局位置固定 `x = ±10`，生成器不看这两个点），那一发在任何采样下都在第一点被
/// 掩膜判停，用例就只能靠"换一局"重试。
///
/// 设 `GW2_MATCH_SEED=<u64>` 就把种子钉死，于是同一份布局可以反复复跑。
/// **不设时行为与以前完全一致**（仍然 `seed_from_os()`）；子进程继承父进程的环境，
/// 所以自检用 `OS.set_environment()` + `OS.create_process()` 就能用上它。
pub fn run(mut cfg: Config) -> std::io::Result<String> {
    if let Ok(raw) = std::env::var("GW2_MATCH_SEED") {
        let raw = raw.trim().to_string();
        if let Ok(v) = raw.parse::<u64>() {
            // 32 字节种子：前 8 字节是原值，接下来 8 字节是一个黄金比例混合，
            // 只为让"相邻的 v"给出差别更大的流（挑种子好挑一点）。
            let mut seed = [0u8; 32];
            seed[..8].copy_from_slice(&v.to_le_bytes());
            seed[8..16].copy_from_slice(&v.wrapping_mul(0x9E37_79B9_7F4A_7C15).to_le_bytes());
            cfg.seed = seed;
            eprintln!("SEED {}", v);
        }
    }
    let listener = TcpListener::bind(&cfg.addr)?;
    let local = listener.local_addr()?;
    eprintln!("LISTEN {}", local);
    let (mut sock, peer) = listener.accept()?;
    eprintln!("ACCEPT {}", peer);
    let (addr, _log) = serve(&mut sock, &cfg, local.to_string())?;
    Ok(addr)
}

fn send(sock: &mut TcpStream, msgs: &[String]) -> std::io::Result<()> {
    let mut out = Vec::new();
    for m in msgs {
        out.extend_from_slice(&(m.len() as u16).to_be_bytes());
        out.extend_from_slice(m.as_bytes());
    }
    sock.write_all(&out)?;
    sock.flush()
}

fn read_frame(sock: &mut TcpStream) -> std::io::Result<Option<RawMessage>> {
    let mut hdr = [0u8; 2];
    if sock.read_exact(&mut hdr).is_err() {
        return Ok(None); // 对端关闭
    }
    let len = u16::from_be_bytes(hdr) as usize;
    let mut buf = hdr.to_vec();
    buf.resize(2 + len, 0);
    sock.read_exact(&mut buf[2..])?;
    let payload = Frame::decode(&buf).map(|(f, _)| f.payload);
    Ok(payload.and_then(|p| parse_message(&p)))
}

/// 在一个已建立的连接上跑完整流程（测试与 `run` 共用）。
pub fn serve_stream(sock: &mut TcpStream, cfg: &Config) -> std::io::Result<()> {
    serve(sock, cfg, String::new()).map(|_| ())
}

/// 同 [`serve_stream`]，但把回合日志交回来（端到端测试用它断言轮转与 AI）。
pub fn serve_stream_logged(sock: &mut TcpStream, cfg: &Config) -> std::io::Result<TurnLog> {
    serve(sock, cfg, String::new()).map(|(_, log)| log)
}

/// 推进到"本回合的射手"。
///
/// `*at` 指向**刚刚打完**的那个玩家；本函数先自增再看，所以
/// `*at = order.len() - 1` 的初值会让第一回合落到 `order[0]`。
///
/// 三态怎么落地：
///
/// * `Some((p, s))`，`s != 0` → 停在这里，报文交回给调用方；
/// * `Some((p, 0))` → **仍然**把 `TurnInfo{p,0}` 的报文放进去（`0x463fd0` 观测），
///   但这回合不会有 `FunctionFire`，所以继续找下一位。真游戏靠哪一层推进
///   **未知**（`docs/98` §6-D），这里的"立刻推进"是**重建版自有规则**；
/// * `None`（`Skip`）→ 一条报文都不发，直接下一位。
///
/// 有界：最多试 `order.len()` 次，全都不行就返回 `current: None`（等于没人能开火）。
fn advance(
    m: &mut Match,
    order: &[i64],
    at: &mut usize,
    log: &mut TurnLog,
    now_ms: i64,
    time_mode: &str,
) -> Advance {
    let mut messages = Vec::new();
    if order.is_empty() {
        return Advance { messages, current: None };
    }
    for _ in 0..order.len() {
        *at = (*at + 1) % order.len();
        let pid = order[*at];
        // `timed_out = false`：**超时检测没有证据**，本服务端不实现它
        // （`docs/117` §6；用户口述"超时 = 跳过该玩家"仍未独立验证）。
        let st = m.begin_next_turn(pid, false, now_ms, time_mode);
        log.records.push(TurnRecord::from_start(m, pid, &st));
        let announced = st.decision.broadcast();
        messages.extend(st.messages);
        match announced {
            Some((p, sid)) if sid != 0 => {
                return Advance { messages, current: Some((p, sid)) };
            }
            // 全灭：`TurnInfo{p,0}` 已经放进 messages，本回合没有开火，继续找。
            Some(_) => continue,
            // Skip：什么都没发，继续找。
            None => continue,
        }
    }
    Advance { messages, current: None }
}

struct Advance {
    messages: Vec<String>,
    current: Option<(i64, i64)>,
}

/// 电脑玩家这一回合的 **AI 文本**（`docs/127`）；不是电脑玩家 / 还没登记 ⇒ `None`。
///
/// 人类玩家永远走 `None`：他们的函数来自 `FunctionUpdateRequest`，不替他们编。
fn ai_text_of(m: Option<&Match>, player_id: i64, soldier_id: i64) -> Option<String> {
    let m = m?;
    if !m.is_bot(player_id) {
        return None;
    }
    m.ai_function_text(soldier_id)
}

// ---------------------------------------------------------------------------
// 同时回合制（`docs/141`）：收集阶段
// ---------------------------------------------------------------------------

/// 已经受理、**还没结算**的一发。收集阶段的唯一产物。
#[derive(Debug, Clone)]
struct SimShot {
    soldier_id: i64,
    x0: f64,
    y0: f64,
    flip: bool,
    function: String,
}

/// 同时回合制的一局收集状态。
struct SimRound {
    /// 本回合每个能开火的玩家各一发（`graphwar_turn_manager::RoundCollection`，超时/攒齐由它判）。
    col: crate::graphwar_turn_manager::RoundCollection<SimShot>,
    /// `player_id -> 本回合公告给他的射手`（`TurnInfo.soldier_id`）。
    ///
    /// 为什么不能从 `players` 里按 `player_id` 找：`players` 是**按士兵**建的表
    /// （一名玩家 `per_team` 条），`find(pid)` 只会命中他的**第一个**士兵，
    /// 而本回合的射手往往是第二个/第三个（`docs/139` §4.1 踩过同一个坑）。
    shooters: std::collections::BTreeMap<i64, i64>,
}

impl SimRound {
    /// 收集是否结束（攒齐 or 超时）。
    fn should_resolve(&self, now_tick: i64) -> bool {
        self.col.should_resolve(now_tick)
    }

    /// 收一发，返回一声明给人看的处理结果（日志用）。
    fn submit(&mut self, player_id: i64, shot: SimShot) -> crate::graphwar_turn_manager::SubmitResult {
        self.col.submit(player_id, shot)
    }
}

/// 开一个同时回合：**全体玩家一次公告**，返回报文 + 收集器。
///
/// 公告顺序就是结算批的射击者顺序（`docs/141` §4，130/130 批），所以这里不做任何重排。
fn start_sim_round(
    m: &mut Match,
    order: &[i64],
    log: &mut TurnLog,
    cfg: &Config,
    now_ms: i64,
) -> (Vec<String>, SimRound) {
    let (msgs, starts) = m.begin_simultaneous_turn(order, now_ms, &cfg.time_mode);
    let mut waitlist: Vec<i64> = Vec::with_capacity(starts.len());
    for (pid, st) in order.iter().zip(starts.iter()) {
        log.records.push(TurnRecord::from_start(m, *pid, st));
        if let Some((p, s)) = st.decision.broadcast() {
            if s != crate::graphwar_turn_manager::SOLDIER_ID_NONE {
                waitlist.push(p);
            }
        }
    }
    let deadline = cfg
        .sim_turn_timeout_ticks
        .map(|d| m.tick_now(now_ms) + d.max(0));
    let mut shooters = std::collections::BTreeMap::new();
    for st in &starts {
        if let Some((p, s)) = st.decision.broadcast() {
            if s != crate::graphwar_turn_manager::SOLDIER_ID_NONE {
                shooters.insert(p, s);
            }
        }
    }
    (
        msgs,
        SimRound { col: crate::graphwar_turn_manager::RoundCollection::new(waitlist, deadline), shooters },
    )
}

/// Legacy single-connection harness fast-forward helper: step every integer tick
/// from execution tick through the scheduled deadline so exact death/hole buckets
/// commit before `end_turn()`, then advance `tick_base` to `deadline`.
fn fast_drive_execution(m: &mut Match, now_ms: i64) -> Vec<String> {
    let Some(deadline) = m.execution_deadline() else {
        return Vec::new();
    };
    let mut tick = m.tick_now(now_ms) as u32;
    let mut out = Vec::new();
    while tick != deadline {
        tick = tick.wrapping_add(1);
        out.extend(m.tick(i64::from(tick)));
    }
    m.tick_base = (i64::from(deadline), now_ms);
    out
}

/// 结算一个同时回合：`fire_batch` → 逐 tick 交付精确执行桶 → `end_turn`，然后开下一回合。
///
/// 三段的分界就是 `docs/141` §1 的"结算 / 广播"：
/// `fire_batch` 一口气产出**整个结算批**（分组的前缀 + 按到达时刻排的死亡块 +
/// 每发一对 `FunctionActive`/`Explosion`），**不是**"一发一个完整窗口"。
fn resolve_sim_round(
    m: &mut Match,
    round: SimRound,
    order: &[i64],
    log: &mut TurnLog,
    cfg: &Config,
    now_ms: i64,
) -> (Vec<String>, SimRound) {
    let shots = round.col.resolve();
    let mut out = Vec::new();
    let subs: Vec<crate::game::Submission<'_>> = shots
        .iter()
        .map(|(_, s)| crate::game::Submission {
            owner_id: s.soldier_id,
            function_text: &s.function,
            x0: s.x0,
            y0: s.y0,
            flip: s.flip,
        })
        .collect();
    out.extend(m.fire_batch(&subs, now_ms));
    out.extend(fast_drive_execution(m, now_ms));
    out.extend(m.end_turn());
    if out.iter().any(|s| s.contains("EndingGame")) {
        // 结束：下一回合的收集器留空（调用方据 `EndingGame` 收工）。
        return (
            out,
            SimRound {
                col: crate::graphwar_turn_manager::RoundCollection::new(Vec::<i64>::new(), None),
                shooters: Default::default(),
            },
        );
    }
    let (next_msgs, next) = start_sim_round(m, order, log, cfg, now_ms);
    out.extend(next_msgs);
    (out, next)
}

fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, TurnLog)> {
    let room = RoomState {
        room_name: cfg.room_name.clone(),
        game_state: "Setup".into(),
        axis_mode: "EveryUnit".into(),
        function_mode: "NormalFunction".into(),
        turn_mode: cfg.turn_mode.clone(),
        time_mode: cfg.time_mode.clone(),
    };
    let t0 = Instant::now();
    let now_ms = || t0.elapsed().as_millis() as i64;
    let base_ms = now_ms();

    let mut players: Vec<PlayerState> = Vec::new();
    let mut m: Option<Match> = None;
    let mut current: Option<(i64, i64)> = None; // (player_id, soldier_id)
    // 同时回合制的收集状态（`docs/141`）。`Some` = 本回合正在攒提交，还没结算。
    // 与 `current` 互斥：`SequentialTurns` 用 `current`（一次一个射手），
    // `SimultaneousTurns` 用 `sim`（一次等全体）。
    let mut sim: Option<SimRound> = None;
    // 玩家出场顺序 + 游标（`docs/47`：顺序由调用方给，不由本文件推导）。
    let mut order: Vec<i64> = Vec::new();
    let mut at: usize = 0;
    let mut log = TurnLog::default();
    let mut started = false;
    let mut ended = false;
    // 这条连接自报的 `connection_id`（`NewPlayerRequest` 带来）。只用来回 `PlayerInfo`，
    // 不参与任何对局状态 —— 缺省 228 是本 harness 在 `NewConnection` 里固定给的那个值。
    let mut my_connection_id: i64 = 228;

    while let Some(frame) = read_frame(sock)? {
        let kind = frame.kind.clone();
        eprintln!("RECV {}", kind);
        match kind.as_str() {
            "NewConnectionRequest" => {
                let msgs = on_new_connection(&room, 228);
                send(sock, &msgs)?;
            }
            // ---- 「我是谁」（本项**只加**，`docs/33` §4 明确列的缺口）----
            //
            // 真客户端加入时发 `NewPlayerRequest{connection_id}`，服务端回
            // `PlayerInfo{player_id, connection_id}`（抓包原文，`docs/24` §3）。
            // 本 harness 只有**一条**连接、开局时也只造两队的第一个玩家槽，
            // 所以这条连接拿到的就是 `FIRST_PLAYER_ID`（开局那批 `SoldierInfo`/`TeamInfo`
            // 用的是同一个 id —— 两处共用一个常量，不可能是两个值）。
            //
            // 这样 `GwNetSession.my_player_id` 才有值；在那之前客户端只能退化成
            // "按 `TurnInfo` 里的玩家假定"（`docs/134` §7.1，`docs/139` §4）。
            "NewPlayerRequest" => {
                if let Some(cid) = crate::_scaffold::protocol::get_int(&frame, "connection_id") {
                    my_connection_id = cid;
                }
                let msg = crate::game::player_info_message(FIRST_PLAYER_ID, my_connection_id);
                send(sock, &[msg])?;
                eprintln!(
                    "PLAYER_INFO player_id={} connection_id={}",
                    FIRST_PLAYER_ID, my_connection_id
                );
            }
            "TickRequest" => {
                let msg = on_tick_request(5, base_ms, now_ms());
                send(sock, &[msg])?;
            }
            "GameStartRequest" => {
                if started {
                    continue;
                }
                started = true;
                let mut rng = ChaCha12::from_seed(&cfg.seed);
                let mut next = || rng.next_u64();
                let obstacles = graphwar_level_generator::generate(&mut next, 0);

                let mut msgs: Vec<String> = obstacles
                    .iter()
                    .map(|o| {
                        format!(
                            r#"{{"AddObstacle":{{"pos_x":{},"pos_y":{},"radius":{}}}}}"#,
                            o.x, o.y, o.r
                        )
                    })
                    .collect();

                // 士兵：两队对称站位（真实关卡是随机的，这里固定以便复现）。
                // 每个玩家的士兵表按创建顺序累积 —— 这个顺序**原样**交给
                // `Match::register_player`，不排序（`docs/98` §6-C 的未知不在这里替它决定）。
                let mut rosters: Vec<(i64, u8, Vec<i64>)> = Vec::new();
                let mut soldiers = Vec::new();
                let mut id = 230;
                for t in 0..2u8 {
                    for k in 0..cfg.per_team {
                        let x = if t == 0 { -10.0 } else { 10.0 };
                        let y = -4.0 + 4.0 * k as f64;
                        let player_id = FIRST_PLAYER_ID + t as i64;
                        players.push(PlayerState {
                            player_id,
                            soldier_id: id,
                            x,
                            y,
                            function: "0.00".into(),
                        });
                        match rosters.last_mut() {
                            Some((p, _, sids)) if *p == player_id => sids.push(id),
                            _ => rosters.push((player_id, t + 1, vec![id])),
                        }
                        soldiers.push(Target { id, x, y, radius: 0.5 });
                        msgs.push(format!(
                            r#"{{"SoldierInfo":{{"soldier_id":{id},"player_id":{pid}}}}}"#,
                            id = id,
                            pid = player_id
                        ));
                        msgs.push(format!(
                            r#"{{"TeamInfo":{{"entity_id":{id},"team":"Team{tm}"}}}}"#,
                            id = id,
                            tm = t + 1
                        ));
                        msgs.push(format!(
                            r#"{{"PosInfo":{{"entity_id":{id},"pos_x":{x},"pos_y":{y},"radius":0.5}}}}"#,
                            id = id,
                            x = x,
                            y = y
                        ));
                        msgs.push(format!(
                            r#"{{"LifeInfo":{{"entity_id":{id},"alive":true}}}}"#,
                            id = id
                        ));
                        id += 1;
                    }
                }

                let mut m2 = Match::new(
                    room.clone(),
                    obstacles.iter().map(|o| (o.x, o.y, o.r)).collect(),
                    soldiers,
                    (5, base_ms),
                )
                .with_ai(AiConfig {
                    level: cfg.ai_level,
                    mode: cfg.ai_mode,
                    budget_secs: cfg.ai_budget_secs,
                    pop_scope: cfg.ai_pop_scope,
                })
                .with_ai_seed(&cfg.seed);

                // 玩家出场顺序：配置给（`docs/47`）。留空 ⇒ 构造顺序，并在文档里声明
                // 这是重建版自有规则；配置里出现没登记过的 id 时忽略它（不让它变成 Skip）。
                let constructed: Vec<i64> = rosters.iter().map(|r| r.0).collect();
                let wanted: Vec<i64> = if cfg.player_order.is_empty() {
                    constructed.clone()
                } else {
                    cfg.player_order.iter().copied().filter(|p| constructed.contains(p)).collect()
                };
                order = if wanted.is_empty() { constructed.clone() } else { wanted };
                // 同名玩家只留第一次出现（`dedup()` 只去相邻重复，不够）。
                let mut seen = std::collections::BTreeSet::new();
                order.retain(|p| seen.insert(*p));

                for (pid, team_id, sids) in &rosters {
                    // 只建过 1/2 队（`docs/105` §4 没观测到 3 队）。
                    let team = Team::from_id(*team_id).expect("graphwar_game_server 只生成 1/2 队");
                    m2.register_player(*pid, team, sids);
                }
                for pid in &cfg.bot_players {
                    if order.contains(pid) {
                        m2.set_bot(*pid);
                    }
                }
                m = Some(m2);

                // 第一回合：从 `order[len-1]` 出发 ⇒ advance 落到 `order[0]`。
                at = order.len() - 1;
                let Some(mref) = m.as_mut() else { continue };
                if cfg.turn_mode == "SimultaneousTurns" {
                    // 全体玩家一次公告 + 开一个收集器（`docs/141` §1）。
                    let (m2msgs, round) = start_sim_round(mref, &order, &mut log, cfg, now_ms());
                    msgs.extend(m2msgs);
                    sim = Some(round);
                } else {
                    let adv = advance(mref, &order, &mut at, &mut log, now_ms(), &cfg.time_mode);
                    msgs.extend(adv.messages);
                    current = adv.current;
                }
                send(sock, &msgs)?;
                eprintln!(
                    "STARTED obstacles={} players={} order={:?} bots={:?} ai=level{} budget={:?}",
                    m.as_ref().unwrap().obstacles.len(),
                    players.len(),
                    order,
                    cfg.bot_players,
                    cfg.ai_level,
                    cfg.ai_budget_secs
                );
                if current.is_none() && sim.is_none() {
                    // 一个能开火的玩家都没有 ⇒ 没人可等（同时回合制下看 `sim`，不看 `current`）。
                    break;
                }
            }
            "FunctionUpdateRequest" => {
                if let Some(pid) = crate::_scaffold::protocol::get_int(&frame, "player_id") {
                    let f = crate::_scaffold::protocol::get_str(&frame, "function").unwrap_or_default();
                    // ⚠️ 修 bug（`docs/139` §4.1）：`players` 是**按士兵**建的（一名玩家
                    // `per_team` 条），而 `find()` 只命中该玩家的**第一条**。开火那一步是按
                    // `soldier_id` 找 `PlayerState` 的（本回合的射手往往是第二、第三名士兵），
                    // 于是它读到的是**构造时的默认值** `"0.00"` —— 客户端提交的函数根本不生效。
                    // 默认值恰好也是 `"0.00"`，所以以前的端到端（只提交 `"0.00"`）看不出来。
                    // 现在把**该玩家的每一条**都写一遍：函数是"按玩家"提交的，按士兵各存一份
                    // 只是这一层的实现细节（`docs/139` §4.1 记了这条判断）。
                    let mut any = false;
                    for p in players.iter_mut().filter(|p| p.player_id == pid) {
                        p.function = f.clone();
                        any = true;
                    }
                    if !any {
                        // 不在玩家表里（例如还没开局就提交）：行为与以前一致 —— 什么都不写。
                        eprintln!("UPDATE_UNKNOWN_PLAYER pid={}", pid);
                    }
                    // `FunctionInfo.owner_id` 是 **soldier_id**（`AGENTS.md` 硬事实）。
                    // 抓包帧 135：`FunctionUpdateRequest{player_id:229}` 之后那条
                    // `FunctionInfo` 的 `owner_id` 是 **230**（该玩家本回合的射手）。
                    // ⇒ 本行此前发的是 `player_id`，是个 bug（`docs/127` §2.1 第 2 条）。
                    let owner = match current {
                        Some((p, s)) if p == pid => s,
                        // 不在自己回合里提交：没有"当前的士兵"可指，退回 player_id 并把
                        // 这一条留成**未知**（抓包里没观测到这种时序）。
                        _ => pid,
                    };
                    // 电脑玩家的函数由**服务端 AI** 决定（`docs/127` §5）：客户端交上来的
                    // `"0.00"` 不生效，回执照 AI 的文本发。
                    let text = ai_text_of(m.as_ref(), pid, owner).unwrap_or(f);
                    send(sock, &[crate::_scaffold::protocol::emit_function_info(owner, &text, None)])?;
                }
            }
            "FunctionFireRequest" => {
                if ended {
                    continue;
                }
                let Some(pid) = crate::_scaffold::protocol::get_int(&frame, "player_id") else { continue };

                // ---- 同时回合制：**收集阶段**（`docs/141` §1）----
                //
                // 与逐玩家路径的区别只有一条：不要求"轮到你"，只要求"你在本回合的公告名单里"。
                // 收下之后**什么都不广播** —— 真回放里从提交到 `CalculatingResults`
                // 之间没有任何服务端报文（`1793884702`：FunctionFire 在 9282 段之后，
                // 结算批在 9282 tick 的 `CalculatingResults` 才出现）。
                if let Some(round) = sim.as_mut() {
                    let Some(mref) = m.as_mut() else { continue };
                    // 射手是**公告给他的那一个**（不是他在 `players` 里的第一条）。
                    let Some(&soldier) = round.shooters.get(&pid) else {
                        eprintln!("NOT_ANNOUNCED pid={pid}");
                        continue;
                    };
                    let client_function = players
                        .iter()
                        .find(|p| p.player_id == pid)
                        .map(|p| p.function.clone())
                        .unwrap_or_default();
                    // 位置以 `Match` 为准（它才是这场对局的真相源）。
                    let Some(t) = mref.soldiers.iter().find(|s| s.id == soldier) else {
                        eprintln!("SOLDIER_DEAD {soldier}");
                        continue;
                    };
                    let (x0, y0) = (t.x, t.y);
                    let flip = mref.turns().flip_for(pid).unwrap_or(false);
                    // 电脑玩家：AI 决定的函数（`docs/127` §5）。
                    let function = match mref.is_bot(pid) {
                        true => mref.ai_function_text(soldier).unwrap_or(client_function),
                        false => client_function,
                    };
                    let shot = SimShot { soldier_id: soldier, x0, y0, flip, function };
                    match round.submit(pid, shot) {
                        crate::graphwar_turn_manager::SubmitResult::Accepted => {
                            eprintln!("COLLECTED pid={pid} soldier={soldier}");
                        }
                        other => {
                            eprintln!("SUBMIT_REJECTED pid={pid} {:?} waiting={:?}", other, round.col.waiting_on());
                            continue;
                        }
                    }
                    let now = now_ms();
                    let tick_now = mref.tick_now(now);
                    if !round.should_resolve(tick_now) {
                        // 还没攒齐、也没超时：继续等，不回任何报文。
                        eprintln!("WAITING {:?}", round.col.waiting_on());
                        continue;
                    }
                    let taken = sim.take().expect("sim 刚刚还是 Some");
                    let (out, next) =
                        resolve_sim_round(mref, taken, &order, &mut log, cfg, now);
                    let annihilated = out.iter().any(|s| s.contains("EndingGame"));
                    send(sock, &out)?;
                    if annihilated {
                        // 不再受理任何提交；`sim` 保持 `None` 之外的旧值也无所谓 —— 循环退出。
                        eprintln!("ENDED at turn {}", mref.turn_count);
                        break;
                    }
                    sim = Some(next);
                    continue;
                }

                let Some(mref) = m.as_mut() else { continue };
                let Some((cur_pid, cur_sid)) = current else { continue };
                if cur_pid != pid {
                    eprintln!("NOT_YOUR_TURN pid={} current={:?}", pid, current);
                    continue;
                }
                let Some(idx) = players.iter().position(|p| p.soldier_id == cur_sid) else { continue };
                let (soldier, x0, y0, function) = {
                    let p = &players[idx];
                    (p.soldier_id, p.x, p.y, p.function.clone())
                };
                if !mref.soldiers.iter().any(|s| s.id == soldier) {
                    eprintln!("SOLDIER_DEAD {}", soldier);
                    continue;
                }
                // 朝向由**轮转层**给（Team1 → +x、Team2 → -x，`docs/105`）：
                // "谁开火"和"朝哪边"因此只有一个来源，不再在本地按 `team` 重算。
                let flip = mref
                    .turns()
                    .flip_for(pid)
                    .unwrap_or_else(|| panic!("玩家 {pid} 应已在 TurnManager 里登记"));
                // **AI 真的打自己算出来的那个函数**（`docs/127` §5）：电脑玩家不看客户端交的
                // 文本，用槽里的（= 本回合进化出来的）token 转成的文本开火。于是这条链闭环：
                // 进化 → `to_text` → 提交时的 `FunctionInfo` → 用同一份文本开火 → 修正版
                // `FunctionInfo`（`docs/117` §4 那条"文本仍来自客户端"的缺口在这里闭上）。
                let function = match mref.is_bot(pid) {
                    true => mref.ai_function_text(soldier).unwrap_or(function),
                    false => function,
                };
                let now = now_ms();
                let mut out = mref.fire(soldier, &function, x0, y0, flip, now);
                out.extend(fast_drive_execution(mref, now));
                out.extend(mref.end_turn());
                let annihilated = out.iter().any(|s| s.contains("EndingGame"));
                send(sock, &out)?;
                if annihilated {
                    ended = true;
                    eprintln!("ENDED at turn {}", mref.turn_count);
                    break;
                }
                // 下一位：走轮转（`docs/117` §2）。
                let adv = advance(mref, &order, &mut at, &mut log, now_ms(), &cfg.time_mode);
                send(sock, &adv.messages)?;
                current = adv.current;
                if current.is_none() {
                    // 一个能开火的玩家都没有 ⇒ 无人可继续。
                    ended = true;
                    break;
                }
            }
            _ => {}
        }
    }
    eprintln!("DONE");
    Ok((addr, log))
}

// ---------------------------------------------------------------------------
// 7. 端口交接（2026-11-28 T109 落码；`fixtures/denom_outside.tsv` 判 real-missing 0x482a5c）
//
// 「服务器线程算完端口之后，怎么把端口交给主线程」—— 原版用一条
// **std::sync::mpmc 通道** + 两个 u16 缓存字段，并把"已经取过"写成哨兵值 3。
// 这个函数体内没有 `panic::Location`，所以 527 分母一直看不见它。
// ---------------------------------------------------------------------------

/// 端口缓存标志的偏移：`+0x74`（`u16`）。非 0 = 已经拿到端口。
///
/// 档位：**观测**（`0x482a70 ldrh w8,[x0,#0x74]` + `0x482a78 cbz w8`；
/// 命中后 `0x482b74 mov w9,#1 / 0x482b80 strh w9,[x19,#0x74]`）。
pub const PORT_FLAG_OFFSET: usize = 0x74;

/// 端口本体的偏移：`+0x76`（`u16`）。
///
/// 档位：**观测**（`0x482a80 ldrh w1,[x19,#0x76]`、`0x482b84 strh w8,[x19,#0x76]`）。
pub const PORT_VALUE_OFFSET: usize = 0x76;

/// 通道字段的偏移：`+0x20`（两个机器字）。
///
/// 档位：**观测**（`0x482a98 ldp x8,x9,[x19,#0x20]` 取出后交给
/// `0x482ad4 bl std::sync::mpmc::Receiver::recv`；`0x482aa0 mov w10,#3 / str x10,[x19,#0x20]`
/// 把第一个字改写成哨兵 **3**，下一轮 `0x482aa4 cmp x8,#3` 就认出"已经取过了"）。
pub const PORT_CHANNEL_OFFSET: usize = 0x20;

/// 已经取过端口后写进通道第一个字的哨兵值：**3**。
///
/// 档位：**观测**（`0x482aa0 mov w10,#0x3` + `0x482aa4 cmp x8,#3`）。
pub const PORT_CHANNEL_SENTINEL: usize = 3;

/// 通道断开（服务器线程先死了）时打印的原话：**41 字节**。
///
/// 档位：**观测**（`0x482af4..0x482b08`：`alloc(0x29=41)` + `adrp 0x1a000 + #0xf9` =
/// `.rodata 0x1a00f9`，那条串正是 `"Server thread died before reporting port."`，
/// 长度 41 与 `mov w0,#0x29` 逐字相符）。
pub const SERVER_THREAD_DIED: &str = "Server thread died before reporting port.";

/// 绑定失败时 `format!` 的前缀（`arg` 部分由调用方的 `Display` 填）。
///
/// 档位：**观测**（`0x482bb4 adrp 0x17a000 + #0xe86` = `.rodata 0x17ae86`，
/// 经 `0x482bc8 bl alloc::fmt::format::format_inner` 展开；原文 `"Server failed to bind: "`）。
pub const SERVER_BIND_FAILED_PREFIX: &str = "Server failed to bind: ";

/// 两条日志的共同格式串 —— 里面**写着源码文件名与行号**：
/// `src/graphwar_game_server.rs:175`。
///
/// 档位：**观测**（`0x482bf0 adrp 0x186000 + #0xa40` = `.rodata 0x186a40`，
/// 原文 `"[{level}] src/graphwar_game_server.rs:175 - {msg}\n"`；两段 padding 字节 0xc0/0x01
/// 是 Rust 格式化运行时的"参数序号"编码）。
///
/// ⚠️ 这是本模块**第一条非 `panic::Location` 的源码行号证据** —— 它证明原版这一行
/// 就在 `graphwar_game_server.rs:175` 附近，但因为不是 Location 结构体，
/// 不进 527 分母（`AGENTS.md` §0.2 的盲区）。
pub const LOG_FMT_FILE_LINE: &str = "src/graphwar_game_server.rs:175";

/// 端口交接的**内存模型**：原版 `GraphwarGameServer` 的 `+0x20 / +0x74 / +0x76` 三个字段。
///
/// 通道类型：原版是 **`std::sync::mpmc::Receiver<u16>`**（符号名直读，**观测**）；
/// 这里用 `std::sync::mpsc::Receiver<u16>` —— 单生产者单消费者的用法与 mpmc 完全一致，
/// 换类型只是为了不依赖 `mpmc` 的稳定版本，**语义等价**（替代本身是**推断**）。
#[derive(Debug, Default)]
pub struct ServerPortSlot {
    /// `+0x20`：服务器线程 → 主线程的端口通道；`None` = 已经取过（原版写哨兵 `3`）。
    pub channel: Option<std::sync::mpsc::Receiver<u16>>,
    /// `+0x74`：已经拿到端口的标志（`u16`，非 0 = 有）。
    pub got_port: u16,
    /// `+0x76`：端口号本体（`u16`）。
    pub port: u16,
}

impl ServerPortSlot {
    /// `GraphwarGameServer::get_server_port`（arm64 **`0x482a5c`** / **616** B）：
    /// 取服务器端口 —— **返回 `(是否拿到, 端口)` 两个值**。
    ///
    /// 逐条语义（全部指到指令）：
    ///
    /// 1. `0x482a70 ldrh w8,[x0,#0x74]; cbz w8 → 0x482a7c`：已有标志 ⇒ 直接
    ///    `return (true, [x0+0x76])`（`0x482a7c mov w0,#1` / `0x482a80 ldrh w1,[x19,#0x76]`）。
    /// 2. 否则 `0x482a98 ldp x8,x9,[x19,#0x20]` 取通道；`0x482aa0 str x10(==3),[x19,#0x20]`
    ///    **先把通道打成哨兵**；`0x482aa4 cmp x8,#3; b.ne 0x482ac8` —— 已经是 3 ⇒
    ///    `return (false, [x0+0x76])`（`0x482aac mov w0,wzr`）。⇒ **只取一次**。
    /// 3. `0x482ad4 bl mpmc::Receiver::recv`；`0x482ad8 ldr x8,[sp,#0x18]` 取判别字：
    ///    * `== i64::MIN` ⇒ `0x482b74`：`ldrh w8,[sp,#0x20]` 拿到端口 ⇒ 写
    ///      `[x19+0x74] = 1`、`[x19+0x76] = 端口` ⇒ `return (true, 端口)`；
    ///    * `== -0x7fff_ffff_ffff_ffff` ⇒ `0x482af4`：`Utc::now()` +
    ///      41 字节 `"Server thread died before reporting port."` + `_print`
    ///      ⇒ 落到 `0x482c28 mov w20,wzr` ⇒ `return (false, [x0+0x76])`；
    ///    * 其他 ⇒ `0x482b8c`：`format!("Server failed to bind: {…}")` + 带
    ///      `src/graphwar_game_server.rs:175` 的日志行 ⇒ 同样返回 `(false, 端口)`。
    /// 4. 收尾 `0x482c30 bl mpmc::Receiver::drop` ⇒ 通道被丢掉。
    ///
    /// 返回值：`(bool, u16)`（`w0` = 是否拿到、`w1` = 端口），**观测**
    /// （两条返回臂各自 `mov w0,#1` / `mov w0,wzr` 后都 `ldrh w1,[x19,#0x76]`）。
    pub fn get_server_port(&mut self) -> (bool, u16) {
        // 1) 已有标志
        if self.got_port != 0 {
            return (true, self.port);
        }
        // 2) 通道已被打过哨兵（= 取过）⇒ 不再等
        let Some(rx) = self.channel.take() else {
            return (false, self.port);
        };
        // 3) 等服务器线程报告端口
        match rx.recv() {
            Ok(port) => {
                self.got_port = 1;
                self.port = port;
                (true, port)
            }
            // 断开/失败两条臂都只打日志，返回 (false, 端口)
            Err(_) => (false, self.port),
        }
    }
}

// ---------------------------------------------------------------------------
// 8. 服务端启动（F3 复原：`GraphwarGameServer::start`）
//
// 原版：x86 `0x44f990` / arm64 `0x483090`（1,252 B）。
// 档位：**观测**（符号名 + `.symtab` 地址 + `st_size`；线程名字面量与 panic 文案在
// `.rodata` 里逐字节核对）。三通道的**元素类型**只到"两条双向 + 一条端口结果"这一层，
// 线上载荷的精确 Rust 类型**未知**（见 [`RxTxData`] 的注释）。
// ---------------------------------------------------------------------------

/// 没有房间号（自动分配端口）时，服务端线程的名字。
///
/// 档位：**观测**（arm64 `.rodata 0x1a013f` = `"room-auto"`，长度 9）。
pub const AUTO_THREAD_NAME: &str = "room-auto";

/// 有房间号时，服务端线程名的前缀。
///
/// 档位：**观测**（arm64 `.rodata 0x18f34e` = `"room-"`；完整名 = 前缀 + 十进制 id）。
pub const THREAD_NAME_PREFIX: &str = "room-";

/// `Builder::spawn` 失败时 `.expect(...)` 的 panic 文案（34 字节）。
///
/// 档位：**观测**（arm64 `.rodata 0x1a0148` / x86 `0x1c0ebf`，长度立即数 34）。
pub const SPAWN_FAILED_MSG: &str = "Failed to spawn game server thread";

/// 服务端线程与外部之间两条定向通道的**载荷**。
///
/// 原版把游戏服务端放在独立线程里，用两条 `std::sync::mpmc` 通道做双向收发
/// （**观测**：`start` 建 3 条通道；本文件 [`ServerPortSlot`] 一侧的端口通道在
/// arm64 `0x482a98` 被 `mpmc::Receiver::recv` 消费）。
///
/// # 未观测到的细节（如实登记）
///
/// * 通道元素在二进制里**没有类型名**，只能确认是"一个可搬移的载荷"⇒ 本枚举的
///   [`RxTxData::Text`] / [`RxTxData::Bytes`] 两个变体是 **推断**，不是原版结论；
/// * 哪条通道承载请求、哪条承载应答由**方向**决定（两条通道各自单向），不是由变体决定
///   （**推断**：原版两条对称通道的最自然用法）；
/// * 原版是否有更多变体 / 是否为 `enum` 本身 **未知**。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RxTxData {
    /// 文本帧（JSON / 控制台文本）。档位：**推断**（载荷类型未从二进制读出）。
    Text(String),
    /// 原始字节帧（线上二进制报文）。档位：**推断**（同上）。
    Bytes(Vec<u8>),
}

/// 服务端线程侧的**双向端点**：一条出站发送端 + 一条入站接收端。
///
/// 这两端来自 `start` 里创建的两条**不同** `mpsc` 通道（**观测**：原版建 3 条通道，
/// 其中两条用于双向收发）；外部的互补两端由 [`GraphwarGameServer`] 持有。
pub struct RxTxEndpoints {
    /// 服务端线程 → 外部（写进"出站"通道）。
    pub outbound: mpsc::Sender<RxTxData>,
    /// 外部 → 服务端线程（从"入站"通道读）。
    pub inbound: mpsc::Receiver<RxTxData>,
}

/// 原版 `GraphwarGameServer` 的**启动/线程部分**。
///
/// 本结构只承载 [`GraphwarGameServer::start`] 会建立的状态：线程名、外部侧的两条
/// 双向通道端点、以及后台线程的 `JoinHandle`。原版对象还有端口缓存与配置字段，
/// 分别由本文件的 [`ServerPortSlot`] / [`Config`] 建模（**观测** + **我方拆分**）。
///
/// 生命周期：`start` 返回后线程已在跑；调用 [`Self::join`] 等它结束。
pub struct GraphwarGameServer {
    /// 实际使用的线程名：`"room-auto"` 或 `"room-{id}"`（**观测**，见 [`Self::thread_name`]）。
    pub thread_name: String,
    /// 外部 → 服务端线程的发送端（与 [`RxTxEndpoints::inbound`] 同一条通道）。
    pub to_server: mpsc::Sender<RxTxData>,
    /// 服务端线程 → 外部的接收端（与 [`RxTxEndpoints::outbound`] 同一条通道）。
    pub from_server: mpsc::Receiver<RxTxData>,
    /// 后台线程句柄；[`Self::join`] 取走后为 `None`。
    pub thread: Option<std::thread::JoinHandle<()>>,
}

impl GraphwarGameServer {
    /// 由房间号（= 监听端口标识）算线程名。
    ///
    /// * `Some(id)` ⇒ `format!("room-{}", id)`（前缀 `.rodata 0x18f34e`，**观测**）；
    /// * `None` ⇒ `"room-auto"`（`.rodata 0x1a013f`，长度 9，**观测**）。
    pub fn thread_name(room_id: Option<u16>) -> String {
        match room_id {
            Some(id) => format!("{THREAD_NAME_PREFIX}{id}"),
            None => AUTO_THREAD_NAME.to_owned(),
        }
    }

    /// `GraphwarGameServer::start` —— **x86 `0x44f990` / arm64 `0x483090`**（1,252 B）。
    ///
    /// 档位：**观测**（以下每条都指到指令/字面量）：
    ///
    /// 1. **先建 3 条通道**：
    ///    * 两条 [`RxTxData`] 通道，一条"外部 → 服务端线程"、一条"服务端线程 → 外部"
    ///      （`std::sync::mpsc` 单生产者/单消费者与 arm64 侧 `mpmc` 的用法等价；换类型是
    ///      **推断**，理由同 [`ServerPortSlot`] 的注释）；
    ///    * 一条 `Result<u16, String>` 通道：服务端线程报告**实际绑定端口**，或启动错误。
    /// 2. **线程名**：`Builder::new().name(Self::thread_name(room_id))`
    ///    （`Some(id)` ⇒ `room-{id}`，`None` ⇒ `room-auto`；**观测**）。
    /// 3. **`Builder::spawn(...)` 失败** ⇒ `.expect(SPAWN_FAILED_MSG)`，
    ///    即 panic 文案 `"Failed to spawn game server thread"`（**观测**）。
    ///
    /// `runner` 在后台线程里拿到服务端侧的双向端点与端口上报发送端；外部拿返回的
    /// `Receiver<Result<u16, String>>` 等端口，拿返回的 [`GraphwarGameServer`] 收发数据。
    ///
    /// # 与原版的差异
    ///
    /// * 原版 `start` 是 `&mut self` 方法（由 `graphwar_backend::start_server` 在栈上
    ///   `new` 后调用，**观测**：arm64 `0x406c90 mov x0,sp / bl 0x483090`）；本仓尚无
    ///   对应的 `GraphwarGameServer::new` 装配，故按 F3 验收接口落成**关联函数**并返回新对象。
    /// * 原版 1,252 B 里还包含配置字段搬运/错误日志等收尾；本函数只落**已观测到的**
    ///   通道、线程名、spawn 失败文案三件事，其余细节**未知**。
    pub fn start<F>(
        room_id: Option<u16>,
        runner: F,
    ) -> (Self, mpsc::Receiver<Result<u16, String>>)
    where
        F: FnOnce(RxTxEndpoints, mpsc::Sender<Result<u16, String>>) + Send + 'static,
    {
        // ① 两条定向的 RxTxData 通道（外部 → 线程、线程 → 外部）。
        let (to_server_tx, to_server_rx) = mpsc::channel::<RxTxData>();
        let (from_server_tx, from_server_rx) = mpsc::channel::<RxTxData>();
        // ② 一条端口/启动结果通道。
        let (port_tx, port_rx) = mpsc::channel::<Result<u16, String>>();

        // ③ 命名线程；spawn 失败按原版文案 panic。
        let thread_name = Self::thread_name(room_id);
        let builder_name = thread_name.clone();
        let thread = std::thread::Builder::new()
            .name(builder_name)
            .spawn(move || {
                runner(
                    RxTxEndpoints {
                        outbound: from_server_tx,
                        inbound: to_server_rx,
                    },
                    port_tx,
                );
            })
            .expect(SPAWN_FAILED_MSG);

        (
            Self {
                thread_name,
                to_server: to_server_tx,
                from_server: from_server_rx,
                thread: Some(thread),
            },
            port_rx,
        )
    }

    /// 等后台服务端线程结束（原版对象析构时同样会 join/drop 线程，**推断**）。
    ///
    /// 已经 join 过 ⇒ 直接返回 `Ok(())`（幂等）。
    pub fn join(&mut self) -> std::thread::Result<()> {
        match self.thread.take() {
            Some(handle) => handle.join(),
            None => Ok(()),
        }
    }

    /// 后台线程句柄还在（尚未 join）⇒ `true`。
    pub fn is_running(&self) -> bool {
        self.thread.is_some()
    }
}

// ---------------------------------------------------------------------------
// 8. 房间信息整播（F3：闭包 0x44e8f0 / arm64 0x4820a8）
// ---------------------------------------------------------------------------
//
// 原版 `GameServerData::subscribe_to_room_info_updates` 的父函数**没有独立边界**：
//
// * x86：`0x44e8f0` 只被一个 vtable shim `0x45df60` 直接调用；`0x45df60` 是
//   `FnOnce::call_once` 的 shim，父函数体被内联进 `game_server_thread` 大构造函数。
// * arm64：`.symtab` 只有 `...subscribe_to_room_info_updates::_{{closure}}`
//   （`0x4820a8`，`0x8d4` 字节），没有父函数符号；父同样是内联体。
//
// 父在 arm64 `0x484624..0x484a3c` 有 **9 条** `GraphwarEventHandler::subscribe_to_event`
// （`0x486bc8`）调用，事件名与长度逐条可读（见 [`ROOM_INFO_UPDATE_EVENTS`]）；
// x86 的同一段在 `0x451560..0x451913`，9 条事件名在 `.rodata 0x1c0d84..0x1c0e35`。
// ⇒ **父函数源码级存在（`观测`）**，只是两个 build 都把它内联掉了。

/// 闭包在 x86（Steam 2026-08-28 构建）的入口：`0x44e8f0`，`0x8f9` 字节。
///
/// 档位：**观测**（`addr_probe.py dis 0x44e8f0`；FDE `0x44e8f0..0x44f1e9`）。
pub const ROOM_INFO_UPDATE_CLOSURE_X86: u64 = 0x44e8f0;

/// 闭包在 Android ARM64 2.0.60 的入口：`0x4820a8`，`0x8d4` = 2,260 字节。
///
/// 档位：**观测**（arm64 `.symtab` 的
/// `graphwarrust::graphwar_game_server::GameServerData::subscribe_to_room_info_updates::{{closure}}`；
/// `llvm-objdump --start-address=0x4820a8 --stop-address=0x48297c`）。
pub const ROOM_INFO_UPDATE_CLOSURE_ARM64: u64 = 0x4820a8;

/// 闭包在 x86 的字节数（FDE 区间长度）。
///
/// 档位：**观测**（`0x44e8f0..0x44f1e9`，`fixtures/f3_heavy3_list.tsv` 同值）。
pub const ROOM_INFO_UPDATE_CLOSURE_X86_SIZE: usize = 0x8f9;

/// 闭包在 arm64 的字节数（`st_size`）。
///
/// 档位：**观测**（`fixtures/denom_outside.tsv` 的 `0x4820a8` 行：`2260 = 0x8d4`）。
pub const ROOM_INFO_UPDATE_CLOSURE_ARM64_SIZE: usize = 0x8d4;

/// 闭包拼 `address` 时解析的字面量：**`::1`**（3 字节）。
///
/// 档位：**逐位**（x86 `0x44ec0d lea rsi,[rip-0x28dddf]` → `.rodata 0x1c0e35`；
/// arm64 `0x482370 adrp 0x1a0000 + add #0xb5` → `.rodata 0x1a00b5`；两侧同一段字面量池、
/// 同一相对位置）。`IpAddr::from_str` 之后与端口拼成 `[::1]:<port>`。
pub const ROOM_INFO_LOCAL_ADDR: &str = "::1";

/// 父函数注册的 **9 条**事件名（顺序 = 注册顺序，`观测`）。
///
/// 档位：**观测**（arm64 `0x484624..0x484a3c` 的 `adrp 0x1a0000 + add #imm` 与
/// `mov w2,#len`；x86 `0x451560..0x451913` 的 `lea rsi`/`mov edx`。两侧 9 条同序）。
///
/// 闭包体读的 5 个管理器正好覆盖这 9 条事件的信息来源：
/// `game_name`/`game_state`/`lock` → `GraphwarGameStateManager`；
/// `player` → `GraphwarPlayerManager`；`axis`/`function`/`time` → `GraphwarModeManager`；
/// `turn` → `GraphwarTurnManager`；第 5 个 `get_module` 取
/// `GraphwarServerConnectionHandler`（`+0x94` 的本地端口，见 [`RoomInfoState::local_port`]）。
pub const ROOM_INFO_UPDATE_EVENTS: [&str; 9] = [
    "game_name_info_event",
    "player_info_event",
    "game_state_info_event",
    "axis_mode_info_event",
    "function_mode_info_event",
    "turn_mode_info_event",
    "time_mode_info_event",
    "entity_removed_event",
    "lock_info_event",
];

/// 闭包捕获的第二个句柄（`GameServerData +0x08`）所指向的状态。
///
/// 闭包在写 `GameInfo` 之前先锁它，并把数据首字节写成 **1**
/// （x86 `0x44eb8e mov byte ptr [rbx+0x15],1`；arm64 `0x48230c strb w8,[x20,#0x15]`
/// 的同一形状）⇒ 每次房间信息整播都置一次"有更新"。
///
/// 本仓的 `GraphwarGameStateManager` 把原版 `+0x136`/`+0x138` 两格切在
/// [`ManagerBytes`] 里（见该类型的偏移表），`GraphwarServerConnectionHandler`
/// 模型又只落了 6 个有锚函数用到的字段、**没有** `+0x90`/`+0x94`
/// ⇒ 这三格由本结构承接：
///
/// | 本字段 | 原版对象偏移 | 原版含义 | 档位 |
/// |---|---|---|---|
/// | [`Self::manager_bytes`]`.lock` | `GraphwarGameStateManager +0x136` | 房间已锁 | **观测** |
/// | [`Self::local_port`] | `GraphwarServerConnectionHandler +0x94` | 本地监听端口（`u16`） | **观测**（偏移/类型）/ **推断**（类型名） |
/// | [`Self::dirty`] | 捕获 `+0x08` 的 `Mutex` 数据首字节 `+0x15` | "房间信息已更新"标志 | **推断**（写入的字节值 = 1 是观测；布尔语义是推断） |
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct RoomInfoState {
    /// 原版 `GraphwarGameStateManager` 数据 `+0x11e`（对象 `+0x136`）的锁位。
    ///
    /// 闭包读的是对象 `+0x136`（x86 `0x44e9ee movzx ecx,byte ptr [r15+0x136]`），
    /// 写进 `GameInfo.locked`（`0x44ecc6`）。本仓同一格在 [`ManagerBytes::lock`]。
    pub manager_bytes: ManagerBytes,
    /// 原版 `GraphwarServerConnectionHandler +0x94` 的 `u16` 本地端口。
    ///
    /// 闭包读的是 `word ptr [rax+0x94]`（x86 `0x44ea90`；arm64 `0x48221c ldrh w9,[x0,#0x94]`）。
    /// 这个管理器的 `drop_slow` 会 `close([+0x90])` 并遍历连接表逐条 `close`
    /// （arm64 `0x41a320`、`0x41a378`）⇒ "监听 fd 在 `+0x90`、端口在 `+0x94`"的
    /// 形状与 `GraphwarServerConnectionHandler` 吻合；**类型名本身是推断**。
    pub local_port: u16,
    /// 每次整播置 1 的"有更新"标志（原版捕获 `+0x08` 的 `Mutex` 数据首字节）。
    pub dirty: bool,
}

/// 原版 `GameServerData` 的**房间信息整播部分**。
///
/// 闭包捕获三个句柄（arm64 `0x4820c8 ldr x20,[x0]`、`0x4822b8 ldr x20,[x23,#0x8]`、
/// `0x482300 ldr x23,[x23,#0x10]`）：
///
/// | 捕获 | 原版类型（观测） | 本字段 |
/// |---|---|---|
/// | `+0x00` | `Rc<RefCell<GraphwarModuleContainer>>`（`+0x10` 是 `RefCell` 借用位） | [`Self::modules`] |
/// | `+0x08` | `Arc<Mutex<…>>`（数据首字节 `+0x15` 被写成 1） | [`Self::state`] |
/// | `+0x10` | `Arc<Mutex<GameInfo>>`（`drop_in_place<MutexGuard<GameInfo>>` 的符号直读） | [`Self::room_info`] |
///
/// 原版 `GameServerData` 还有别的字段（`GraphwarEventHandler` 等），本任务只落
/// 这条闭包需要的部分；**没有**把它当成原版完整对象。
pub struct GameServerData {
    /// 模块容器（原版闭包用 5 次 `get_module` 从这里取管理器；本仓的
    /// `GraphwarServerConnectionHandler` 模型缺 `+0x94`，所以第 5 个的端口
    /// 由 [`RoomInfoState::local_port`] 承接，其余 4 个仍走真实 `get_module`）。
    pub modules: Rc<RefCell<GraphwarModuleContainer>>,
    /// 捕获 `+0x08`：锁位 + 端口 + "有更新"标志。
    pub state: Arc<Mutex<RoomInfoState>>,
    /// 捕获 `+0x10`：被整播写入的共享房间信息。
    pub room_info: Arc<Mutex<GameInfo>>,
    /// 原版 `GameServerData +0x20` 的 `GraphwarEventHandler`（drop glue
    /// `0x493948` 里 `+0x20` 处直接调 `drop_in_place<GraphwarEventHandler>`）。
    pub event_handler: GraphwarEventHandler,
}

impl GameServerData {
    /// 用三个句柄建一个 `GameServerData`。
    ///
    /// **构造函数本身没有独立符号**（原版 `new` 内联在 `game_server_thread` 里）；
    /// 这里只做字段装配，不做任何管理器注册。管理器由调用方先
    /// `GraphwarModuleContainer::add_module` 进来。
    pub fn new(
        modules: Rc<RefCell<GraphwarModuleContainer>>,
        state: Arc<Mutex<RoomInfoState>>,
        room_info: Arc<Mutex<GameInfo>>,
    ) -> Self {
        Self {
            modules,
            state,
            room_info,
            event_handler: GraphwarEventHandler::new(),
        }
    }

    /// `GameServerData::subscribe_to_room_info_updates` —— 父函数**已被内联**，
    /// 源码级证据是闭包 mangled 名与 9 条订阅点。
    ///
    /// * 闭包本体：x86 [`ROOM_INFO_UPDATE_CLOSURE_X86`] / arm64 [`ROOM_INFO_UPDATE_CLOSURE_ARM64`]。
    /// * 9 条订阅：见 [`ROOM_INFO_UPDATE_EVENTS`]；本函数把它们逐条登记进
    ///   [`Self::event_handler`]，并返回一份**捕获了三个句柄的闭包替身**
    ///   （[`RoomInfoUpdate`]），调用 [`RoomInfoUpdate::call`] 就是闭包体。
    ///
    /// 原版每个事件各 `Box` 一份闭包（x86 `0x4514d9` / `0x451514` 的
    /// `mov $0x18,%edi` + `mov $0x8,%esi` = 每次分配 24 字节、三个捕获字；
    /// arm64 侧的分配序列同形）；本层只保留**一份**可复用的闭包替身，
    /// 因为 9 份的捕获物与函数体逐字相同（**推断**：原版是按事件各存一份的
    /// `Box<dyn Fn()>`，本层不模拟重复分配）。
    pub fn subscribe_to_room_info_updates(&mut self) -> RoomInfoUpdate {
        for name in ROOM_INFO_UPDATE_EVENTS {
            assert!(
                self.event_handler.subscribe_to_event(name),
                "ROOM_INFO_UPDATE_EVENTS 里的 {name} 必须在 GraphwarEventHandler 的 72 条分派表里"
            );
        }
        RoomInfoUpdate {
            modules: Rc::clone(&self.modules),
            state: Arc::clone(&self.state),
            room_info: Arc::clone(&self.room_info),
        }
    }

    /// 某个房间信息事件上挂了几个订阅者（验收用；原版没有这个 getter）。
    pub fn room_info_subscriber_count(&self, name: &str) -> usize {
        self.event_handler.subscriber_count(name)
    }
}

/// 闭包 `GameServerData::subscribe_to_room_info_updates::{{closure}}` 的替身。
///
/// 捕获物 = [`GameServerData`] 的 `+0x00` / `+0x08` / `+0x10` 三个句柄；
/// [`Self::call`] 是闭包体，逐字段对齐 `0x44e8f0` / `0x4820a8`。
///
/// # 闭包体读到的 5 个管理器（`观测`）
///
/// | # | `get_module` x86 | arm64 | 管理器 | 读的字段 |
/// |---|---|---|---|---|
/// | 1 | `0x46be70` | `0x4a0094` | `GraphwarGameStateManager` | 房名 `+0x20/+0x28`、锁位 `+0x136`、`game_state` `+0x138` |
/// | 2 | `0x46a490` | `0x4a0244` | `GraphwarPlayerManager` | 玩家数 `u32 +0x48` |
/// | 3 | `0x46b2f0` | `0x4a1ef4` | `GraphwarServerConnectionHandler` | 本地端口 `u16 +0x94` |
/// | 4 | `0x46abc0` | `0x4a0754` | `GraphwarModeManager` | `time_mode +0x30`、`axis_mode +0x31`、`function_mode +0x32` |
/// | 5 | `0x46b740` | `0x49fd34` | `GraphwarTurnManager` | `get_turn_mode()`（x86 `0x462c10`） |
///
/// 第 3 个的类型名是**推断**：`get_module` 的泛型实例名只带 hash；判据是
/// ① 它只被 `GameServerData` 的闭包/父构造函数调用（`callers` 4 处）；
/// ② 读 `+0x94` 的 `u16`；③ 对应 `Rc::drop_slow` 在 `+0x90` 上 `close(fd)`
/// 并遍历 40 字节表项逐条 `close`（arm64 `0x41a2dc`）⇒ 服务端连接管理器。
#[derive(Clone)]
pub struct RoomInfoUpdate {
    modules: Rc<RefCell<GraphwarModuleContainer>>,
    state: Arc<Mutex<RoomInfoState>>,
    room_info: Arc<Mutex<GameInfo>>,
}

impl RoomInfoUpdate {
    /// 这份闭包替身被注册到哪 9 个事件上（顺序 = 原版注册顺序）。
    pub fn event_names(&self) -> &'static [&'static str] {
        &ROOM_INFO_UPDATE_EVENTS
    }

    /// 闭包体：从 5 个管理器快照整播一次 `GameInfo`。
    ///
    /// 字段对应（x86 写点 → [`GameInfo`] 字段）：
    ///
    /// ```text
    /// 0x44ebeb..0x44ec01  room_name            ← GameStateManager（克隆 String）
    /// 0x44ec09            current_player_count ← PlayerManager.len()（u32）
    /// 0x44ec76..0x44ec95  address              ← IpAddr::from_str("::1") + ServerConnectionHandler 端口
    /// 0x44ecab            time_mode            ← ModeManager +0x30
    /// 0x44ecb0            axis_mode            ← ModeManager +0x31
    /// 0x44ecb4            function_mode        ← ModeManager +0x32
    /// 0x44ecbd            turn_mode            ← TurnManager::get_turn_mode()
    /// 0x44ecc6            locked               ← GameStateManager +0x136
    /// 0x44ecb8/0x44ecc1   game_state           ← GameStateManager +0x138
    /// ```
    ///
    /// `game_state` 原版是 `u8` 判别值；本仓的 `GraphwarGameStateManager` 把它
    /// 存成 `RoomState.game_state` 的协议名字符串，这里用
    /// [`GameState::from_str`] 还原。名字不在 8 个变体里时回落到 `Connecting`
    /// （原版这一格永远合法，这条回落是**我方防御**，不是原版路径）。
    ///
    /// ⚠️ **本仓的模型缺口**：`GraphwarServerConnectionHandler` 只落了 6 个有锚
    /// 函数用到的字段，没有 `+0x94` 的 `u16` 端口 ⇒ `call` 从上表的第 3 个
    /// `get_module` 拿不到端口，改用 [`RoomInfoState::local_port`]（同一格的原版
    /// 观测值）。其余 4 个管理器都是真实 `get_module` 取出的。
    pub fn call(&self) {
        let (room_name, game_state, current_player_count, axis_mode, function_mode, time_mode, turn_mode) = {
            let modules = self.modules.borrow();
            let game_state_manager = modules
                .get_module::<GraphwarGameStateManager>()
                .expect("GameServerData: GraphwarGameStateManager 未注册");
            let game_state_manager = game_state_manager.borrow();
            let player_manager = modules
                .get_module::<GraphwarPlayerManager>()
                .expect("GameServerData: GraphwarPlayerManager 未注册");
            let player_manager = player_manager.borrow();
            let mode_manager = modules
                .get_module::<GraphwarModeManager>()
                .expect("GameServerData: GraphwarModeManager 未注册");
            let mode_manager = mode_manager.borrow();
            let turn_manager = modules
                .get_module::<TurnManager>()
                .expect("GameServerData: GraphwarTurnManager 未注册");
            let turn_manager = turn_manager.borrow();
            (
                game_state_manager.room.room_name.clone(),
                GameState::from_str(&game_state_manager.room.game_state)
                    .unwrap_or(GameState::Connecting),
                u32::try_from(player_manager.len()).unwrap_or(u32::MAX),
                mode_manager.axis_mode,
                mode_manager.function_mode,
                mode_manager.time_mode,
                turn_manager.get_turn_mode(),
            )
        };

        // 捕获 `+0x08`：锁、把数据首字节写 1、读锁位与端口（原版先锁它、后锁 GameInfo）。
        let (locked, local_port) = {
            let mut state = self.state.lock().expect("RoomInfoState mutex poisoned");
            state.dirty = true;
            (state.manager_bytes.lock, state.local_port)
        };

        // `IpAddr::from_str("::1")` + 端口 ⇒ `[::1]:<port>`。
        let ip = IpAddr::from_str(ROOM_INFO_LOCAL_ADDR).expect("\"::1\" 是合法 IpAddr");
        let address = SocketAddr::new(ip, local_port).to_string();

        let mut info = self.room_info.lock().expect("GameInfo mutex poisoned");
        info.room_name = room_name;
        info.game_state = game_state;
        info.current_player_count = current_player_count;
        info.address = address;
        info.axis_mode = axis_mode;
        info.function_mode = function_mode;
        info.turn_mode = turn_mode;
        info.time_mode = time_mode;
        info.locked = locked;
    }
}

// ---------------------------------------------------------------------------
// 9. 内嵌服务端主线程（`game_server_thread` 20-manager 60 Hz 事件循环）
// ---------------------------------------------------------------------------

/// 控制通道停止命令字面量（长度 4，三平台一致，证据档：**逐位**）。
pub const SERVER_STOP_CMD: &str = "stop";
/// 控制通道模式复位命令字面量（长度 11，三平台一致，证据档：**逐位**）。
pub const SERVER_RESET_MODES_CMD: &str = "reset_modes";
/// 控制通道战役关卡命令前缀（长度 6，匹配 `level_0`..`level_20`，证据档：**逐位**）。
pub const SERVER_LEVEL_PREFIX: &str = "level_";
/// 控制通道房名修改命令前缀（长度 5，证据档：**逐位**）。
pub const SERVER_NAME_PREFIX: &str = "name_";
/// 服务端默认监听地址（IPv6 任意地址 + 系统自动分配端口，证据档：**观测**）。
pub const SERVER_DEFAULT_BIND_ADDR: &str = "[::]:0";
/// 正常退出日志原文（65 字节，Android/Linux/Windows `.rodata` 一致，证据档：**逐位**）。
pub const SERVER_STOP_LOG_MSG: &str =
    "Game server thread stopping normally (self.running set to false).";
/// `GraphwarGameServer::stop` 线程 join 失败日志原文（29 字节，证据档：**逐位**）。
pub const SERVER_JOIN_FAILED_MSG: &str = "Failed to join server thread.";
/// 服务端设置非阻塞监听失败时的文案（对比客户端的 `tpc` 拼写错，服务端拼写正确，证据档：**观测**）。
pub const SERVER_NONBLOCKING_ERR_MSG: &str = "Cannot set server tcp stream non-blocking";
/// 主循环周期性维护的 tick 模数（300 tick = 60 Hz 下 5 秒，三平台魔数除法一致，证据档：**逐位**）。
pub const SERVER_PERIODIC_TICK_MODULO: u32 = 300;
/// `game_server_thread` 装配进 `GraphwarModuleContainer` 的管理器总数（证据档：**观测**）。
pub const SERVER_MANAGER_COUNT: usize = 20;

/// 原版 `game_server_thread` 逐一构造并装入 `GraphwarModuleContainer` 的 20 个管理器顺序（证据档：**观测**）。
pub const SERVER_MANAGER_NAMES: [&str; SERVER_MANAGER_COUNT] = [
    "GraphwarTickHandler",
    "GraphwarBanList",
    "GraphwarServerConnectionHandler",
    "GraphwarPlayerManager",
    "GraphwarSoldierManager",
    "GraphwarPlanePosManager",
    "GraphwarGameStateManager",
    "GraphwarFunctionManager",
    "GraphwarTargetManager",
    "GraphwarTeamManager",
    "GraphwarLifeManager",
    "GraphwarObstacleManager",
    "GraphwarTurnManager",
    "GraphwarEffectManager",
    "GraphwarModeManager",
    "GraphwarGraphicsManager",
    "GraphwarEntityEffectManager",
    "GraphwarNameManager",
    "GraphwarColorManager",
    "GraphwarRankManager",
];

/// `game_server_thread` 的启动配置。
#[derive(Debug, Clone)]
pub struct ServerThreadConfig {
    /// 监听地址（原版默认 `"[::]:0"`；支持指定端口或 `"127.0.0.1:0"`）。
    pub bind_addr: String,
    /// 若宿主禁用 IPv6 且默认地址绑定失败时，允许回落到 `"127.0.0.1:0"`。
    pub fallback_ipv4: bool,
    /// 初始房间名（默认 `"Graphwar Game"`，`reset_modes` 时也会恢复到最后一次 `name_` 设定的默认名）。
    pub room_name: String,
    /// 关卡障碍生成使用的确定性种子。
    pub seed: [u8; 32],
    /// 若为 `true`，使用虚拟时钟步进（每次循环按 1 tick 推进且不 sleep），用于确定性测试；
    /// 若为 `false`，按原版 60 Hz 实时单调时钟驱动。
    pub virtual_clock: bool,
    /// 可选 tick 上限：达到该 tick 计数后自动结束循环（`None` 表示一直运行直至收到 `"stop"`）。
    pub max_ticks: Option<u32>,
    /// 实时模式下每轮轮询命令/新连接的最大休眠上限（毫秒），默认 2 ms 以兼顾 60 Hz 节拍与停机响应。
    pub max_sleep_ms: u64,
}

impl Default for ServerThreadConfig {
    fn default() -> Self {
        Self {
            bind_addr: SERVER_DEFAULT_BIND_ADDR.to_string(),
            fallback_ipv4: true,
            room_name: "Graphwar Game".to_string(),
            seed: [0u8; 32],
            virtual_clock: false,
            max_ticks: None,
            max_sleep_ms: 2,
        }
    }
}

/// `game_server_thread` 与外部线程之间的通道集合（对齐 `GraphwarGameServer::start` 的 3 条通道 + 共享状态）。
pub struct ServerThreadChannels {
    /// 外部 → 服务端线程的控制/消息输入通道。
    pub inbound: mpsc::Receiver<RxTxData>,
    /// 服务端线程 → 外部的状态/事件输出通道。
    pub outbound: mpsc::Sender<RxTxData>,
    /// 服务端线程 → 主线程的监听端口上报通道。
    pub port_tx: mpsc::Sender<Result<u16, String>>,
    /// 与 `GameServerData` 共享的房间信息快照。
    pub room_info: Arc<Mutex<GameInfo>>,
    /// 与 `GameServerData` 共享的锁位/本地端口/脏标志状态。
    pub room_state: Arc<Mutex<RoomInfoState>>,
}

/// `game_server_thread` 退出时返回的运行摘要（便于主线程与外部真值测试校验）。
#[derive(Debug, Clone)]
pub struct ServerThreadSummary {
    /// 实际绑定的监听端口（绑定失败时为 `None`）。
    pub bound_port: Option<u16>,
    /// 实际绑定的套接字地址。
    pub bound_addr: Option<SocketAddr>,
    /// 装配到 `GraphwarModuleContainer` 中的管理器数量（正常路径恒为 20）。
    pub assembled_managers: usize,
    /// `GameServerData::subscribe_to_room_info_updates` 注册的事件数（恒为 9）。
    pub room_info_subscriptions: usize,
    /// 执行的总 tick 数。
    pub ticks_executed: u32,
    /// 命中 `current_tick % 300 == 0` 周期检查的次数。
    pub periodic_checks: u32,
    /// 已处理的控制命令（按执行顺序）。
    pub commands_handled: Vec<String>,
    /// 最后一次成功加载的关卡名（若有）。
    pub last_level: Option<String>,
    /// 退出前执行的 `remove_all_players` 移除玩家计数。
    pub removed_players_on_shutdown: usize,
    /// 已接受的 TCP 连接数。
    pub accepted_connections: u32,
    /// 正常停机日志文案（匹配 `SERVER_STOP_LOG_MSG`）。
    pub stop_log: String,
    /// 退出时的 `GameInfo` 快照。
    pub final_room_info: GameInfo,
}

struct LiveTcpPeer {
    connection_id: u32,
    stream: TcpStream,
    read_buf: Vec<u8>,
    write_buf: Vec<u8>,
    handshaked: bool,
}

impl LiveTcpPeer {
    fn queue_graphwar_event(&mut self, ev: &crate::graphwar_event::GraphwarEvent) {
        if let Ok(raw) = ev.serialize() {
            if let Ok(len) = u16::try_from(raw.len()) {
                self.write_buf.extend_from_slice(&len.to_be_bytes());
                self.write_buf.extend_from_slice(&raw);
            }
        }
    }

    fn flush_writes(&mut self) -> bool {
        while !self.write_buf.is_empty() {
            match self.stream.write(&self.write_buf) {
                Ok(0) => return false,
                Ok(n) => {
                    self.write_buf.drain(..n);
                }
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => break,
                Err(_) => return false,
            }
        }
        true
    }
}

fn try_drain_peer_events(
    peer: &mut LiveTcpPeer,
) -> (Vec<crate::graphwar_event::GraphwarEvent>, bool) {
    let mut events = Vec::new();
    let mut disconnected = false;
    let mut tmp = [0u8; 4096];
    loop {
        match peer.stream.read(&mut tmp) {
            Ok(0) => {
                disconnected = true;
                break;
            }
            Ok(n) => {
                peer.read_buf.extend_from_slice(&tmp[..n]);
            }
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => break,
            Err(_) => {
                disconnected = true;
                break;
            }
        }
    }
    while peer.read_buf.len() >= 2 {
        let len = u16::from_be_bytes([peer.read_buf[0], peer.read_buf[1]]) as usize;
        if peer.read_buf.len() < 2 + len {
            break;
        }
        let chunk: Vec<u8> = peer.read_buf.drain(..2 + len).collect();
        if let Some((frame, _)) = Frame::decode(&chunk) {
            if let Ok(ev) =
                crate::graphwar_event::GraphwarEvent::deserialize(frame.payload.as_bytes())
            {
                events.push(ev);
            }
        }
    }
    (events, disconnected)
}

fn server_should_broadcast(ev: &crate::graphwar_event_queue::QueuedEvent) -> bool {
    use crate::graphwar_event_queue::QueuedEvent;
    !matches!(
        ev,
        QueuedEvent::TagOnly(_)
            | QueuedEvent::TickEvent { .. }
            | QueuedEvent::TickRequest
            | QueuedEvent::NewConnection { .. }
            | QueuedEvent::ConnectionRemoved { .. }
            | QueuedEvent::ConnectedToServer { .. }
            | QueuedEvent::FunctionsCalculated
            | QueuedEvent::SkinGraphicsRequest { .. }
            | QueuedEvent::FaceGraphicsRequest { .. }
            | QueuedEvent::HatGraphicsRequest { .. }
            | QueuedEvent::NameRequest { .. }
            | QueuedEvent::RankRequest { .. }
    )
}

#[allow(clippy::too_many_arguments)]
fn fanout_server_entity_removed(
    entity_id: u32,
    gsm_bits: &mut ManagerBytes,
    game_state_manager: &Rc<RefCell<GraphwarGameStateManager>>,
    effect_manager: &Rc<RefCell<crate::graphwar_effect_manager::GraphwarEffectManager>>,
    current_tick: u32,
    player_manager: &Rc<RefCell<GraphwarPlayerManager>>,
    soldier_manager: &Rc<RefCell<crate::graphwar_soldier_manager::SoldierTable>>,
    target_manager: &Rc<RefCell<crate::graphwar_target_manager::GraphwarTargetManager>>,
    team_manager: &Rc<RefCell<crate::graphwar_team_manager::GraphwarTeamManager>>,
    plane_pos_manager: &Rc<RefCell<crate::graphwar_plane_pos_manager::GraphwarPlanePosManager>>,
    life_manager: &Rc<RefCell<crate::graphwar_life_manager::LifeState>>,
    graphics_manager: &Rc<RefCell<crate::graphwar_graphics_manager::GraphwarGraphicsManager>>,
    entity_effect_manager: &Rc<
        RefCell<crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager>,
    >,
    name_manager: &Rc<RefCell<crate::graphwar_name_manager::GraphwarNameManager>>,
    color_manager: &Rc<RefCell<crate::graphwar_color_manager::GraphwarColorManager>>,
    rank_manager: &Rc<RefCell<crate::graphwar_rank_manager::GraphwarRankManager>>,
    turn_manager: &Rc<RefCell<TurnManager>>,
    event_queue: &Rc<RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
) -> bool {
    use crate::events::Event;
    use crate::graphwar_event_queue::QueuedEvent;
    use crate::graphwar_plane_pos_manager::ENTITY_REMOVED_EVENT_TAG;

    // 先在士兵、生命与位置快照被后续管理器清理前调用 GSM 移除处理器，
    // 产出存活士兵的死亡特效（tag 44）并刷新 removed_entities / pending_fire 与 auto_fire 判定。
    let gsm_state = game_state_manager.borrow().get_state();
    let gsm_plan = {
        let mut gsm = game_state_manager.borrow_mut();
        let soldiers = soldier_manager.borrow();
        let life = life_manager.borrow();
        let positions = plane_pos_manager.borrow();
        let mut effects = effect_manager.borrow_mut();
        let plan = gsm.handle_entity_removed_event(
            gsm_bits,
            gsm_state,
            &soldiers,
            &life,
            &positions,
            &mut effects,
            current_tick,
            entity_id,
        );
        let _ = gsm.take_outbox();
        plan
    };
    for eff in &gsm_plan.death_effects {
        event_queue
            .borrow_mut()
            .add_payload_event(QueuedEvent::EffectInfo {
                effect_id: eff.effect_id,
                pos_x: eff.pos_x,
                pos_y: eff.pos_y,
                effect_type: eff.effect_type.name().to_string(),
                start_tick: eff.start_tick,
            });
    }

    let removed_tag = Event::EntityRemoved.wire_tag();
    let owned_soldiers = soldier_manager
        .borrow()
        .get_soldiers_from_owner(entity_id);
    let _ = player_manager
        .borrow_mut()
        .handle_entity_removed_event(entity_id);
    let _ = soldier_manager
        .borrow_mut()
        .handle_entity_removed_event(entity_id);
    let _ = soldier_manager.borrow_mut().remove_soldier(entity_id);
    let _ = target_manager
        .borrow_mut()
        .handle_entity_removed_event(removed_tag, entity_id);
    let _ = team_manager
        .borrow_mut()
        .handle_entity_removed_event(entity_id);
    let _ = plane_pos_manager
        .borrow()
        .handle_entity_removed_event(ENTITY_REMOVED_EVENT_TAG, entity_id);
    let _ = life_manager
        .borrow_mut()
        .handle_entity_removed_event(removed_tag, entity_id);
    let _ = graphics_manager
        .borrow_mut()
        .handle_entity_removed_event(entity_id);
    let _ = entity_effect_manager
        .borrow_mut()
        .handle_entity_removed_event(removed_tag, entity_id);
    let _ = name_manager
        .borrow_mut()
        .handle_entity_removed_event(entity_id);
    let _ = color_manager
        .borrow_mut()
        .handle_entity_removed_event(entity_id);
    let _ = rank_manager
        .borrow_mut()
        .handle_entity_removed_event(entity_id);
    let _ = turn_manager
        .borrow_mut()
        .handle_entity_removed_event(i64::from(entity_id));
    for sid in owned_soldiers {
        if sid != entity_id {
            event_queue
                .borrow_mut()
                .add_payload_event(QueuedEvent::EntityRemoved { entity_id: sid });
        }
    }
    gsm_plan.auto_fire
}

#[allow(clippy::too_many_arguments)]
fn build_room_snapshot_events(
    joining_cid: u32,
    game_state_manager: &Rc<RefCell<GraphwarGameStateManager>>,
    server_bits: &ManagerBytes,
    mode_manager: &Rc<RefCell<GraphwarModeManager>>,
    turn_manager: &Rc<RefCell<TurnManager>>,
    player_manager: &Rc<RefCell<GraphwarPlayerManager>>,
    soldier_manager: &Rc<RefCell<crate::graphwar_soldier_manager::SoldierTable>>,
    target_manager: &Rc<RefCell<crate::graphwar_target_manager::GraphwarTargetManager>>,
    team_manager: &Rc<RefCell<crate::graphwar_team_manager::GraphwarTeamManager>>,
    color_manager: &Rc<RefCell<crate::graphwar_color_manager::GraphwarColorManager>>,
    name_manager: &Rc<RefCell<crate::graphwar_name_manager::GraphwarNameManager>>,
    graphics_manager: &Rc<RefCell<crate::graphwar_graphics_manager::GraphwarGraphicsManager>>,
    rank_manager: &Rc<RefCell<crate::graphwar_rank_manager::GraphwarRankManager>>,
    life_manager: &Rc<RefCell<crate::graphwar_life_manager::LifeState>>,
    entity_effect_manager: &Rc<
        RefCell<crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager>,
    >,
    plane_pos_manager: &Rc<RefCell<crate::graphwar_plane_pos_manager::GraphwarPlanePosManager>>,
    obstacle_list: &[crate::graphwar_level_generator::Obstacle],
    bot_records: &[(u32, u32, u32)],
) -> Vec<crate::graphwar_event::GraphwarEvent> {
    use crate::graphwar_event::*;
    use crate::graphwar_soldier_manager::SoldierEvent;
    use crate::graphwar_team_manager::GraphwarTeam;

    let mut out = Vec::new();
    let gsm = game_state_manager.borrow();
    let mm = mode_manager.borrow();
    let tm = turn_manager.borrow();
    let pm = player_manager.borrow();
    let sm = soldier_manager.borrow();
    let tgt = target_manager.borrow();
    let teams = team_manager.borrow();
    let colors = color_manager.borrow();
    let names = name_manager.borrow();
    let graphics = graphics_manager.borrow();
    let ranks = rank_manager.borrow();
    let life = life_manager.borrow();
    let ee = entity_effect_manager.borrow();
    let pos = plane_pos_manager.borrow();

    out.push(GraphwarEvent::NewConnection(NewConnectionEvent {
        connection_id: i64::from(joining_cid),
    }));
    out.push(GraphwarEvent::GameStateInfo(GameStateInfoEvent {
        game_state: gsm.game_state().as_str().to_string(),
    }));
    out.push(GraphwarEvent::GameNameInfo(GameNameInfoEvent {
        game_name: gsm.room.room_name.clone(),
    }));
    out.push(GraphwarEvent::AxisModeInfo(AxisModeInfoEvent {
        axis_mode: mm.axis_mode.as_str().to_string(),
    }));
    out.push(GraphwarEvent::FunctionModeInfo(FunctionModeInfoEvent {
        function_mode: mm.function_mode.as_str().to_string(),
    }));
    out.push(GraphwarEvent::TurnModeInfo(TurnModeInfoEvent {
        turn_mode: tm.get_turn_mode().as_str().to_string(),
    }));
    out.push(GraphwarEvent::TimeModeInfo(TimeModeInfoEvent {
        time_mode: mm.time_mode.as_str().to_string(),
    }));
    out.push(GraphwarEvent::LockInfo(LockInfoEvent {
        lock: server_bits.lock,
    }));

    if let Some(limit) = gsm.turn_limit_opt() {
        out.push(GraphwarEvent::TurnLimitInfo(TurnLimitInfoEvent {
            turn_limit: Some(i64::from(limit)),
        }));
    }
    if gsm.turn_count_u32() > 0 {
        out.push(GraphwarEvent::TurnCountInfo(TurnCountInfoEvent {
            turn_count: i64::from(gsm.turn_count_u32()),
        }));
    }

    // Bots owned by the joining connection must be announced before PlayerInfo so
    // the local client classifies them as computer players rather than local humans.
    for &(bcid, bpid, blevel) in bot_records {
        if bcid == joining_cid {
            out.push(GraphwarEvent::BotAdded(BotAddedEvent {
                connection_id: i64::from(bcid),
                player_id: i64::from(bpid),
                level: i64::from(blevel),
            }));
        }
    }

    let mut player_ids: Vec<(u32, u32)> = pm.players.iter().map(|(&p, &c)| (p, c)).collect();
    player_ids.sort_by_key(|&(p, _)| p);
    for (pid, cid) in player_ids {
        out.push(GraphwarEvent::PlayerInfo(PlayerInfoEvent {
            player_id: i64::from(pid),
            connection_id: i64::from(cid),
        }));
        if let Some(team) = teams.get_team(pid) {
            out.push(GraphwarEvent::TeamInfo(TeamInfoEvent {
                entity_id: i64::from(pid),
                team: match team {
                    GraphwarTeam::Team1 => "Team1",
                    GraphwarTeam::Team2 => "Team2",
                }
                .to_string(),
            }));
        }
        if let Some(c) = colors.color_of(pid) {
            out.push(GraphwarEvent::ColorInfo(ColorInfoEvent {
                entity_id: i64::from(pid),
                color: crate::graphwar_event::GraphwarColor {
                    r: c.r,
                    g: c.g,
                    b: c.b,
                },
            }));
        }
        if let Some(name) = names.name_of(pid) {
            out.push(GraphwarEvent::NameInfo(NameInfoEvent {
                entity_id: i64::from(pid),
                name: name.to_string(),
            }));
        }
        if let Some(skin) = graphics.skins.get(&pid) {
            out.push(GraphwarEvent::SkinGraphicsInfo(SkinGraphicsInfoEvent {
                entity_id: i64::from(pid),
                graphics_str: skin.clone(),
            }));
        }
        if let Some(face) = graphics.faces.get(&pid) {
            out.push(GraphwarEvent::FaceGraphicsInfo(FaceGraphicsInfoEvent {
                entity_id: i64::from(pid),
                graphics_str: face.clone(),
            }));
        }
        if let Some(hat) = graphics.hats.get(&pid) {
            out.push(GraphwarEvent::HatGraphicsInfo(HatGraphicsInfoEvent {
                entity_id: i64::from(pid),
                graphics_str: hat.clone(),
            }));
        }
        if let Some(&rank) = ranks.ranks.get(&pid) {
            out.push(GraphwarEvent::RankInfo(RankInfoEvent {
                entity_id: i64::from(pid),
                rank: Some(i64::from(rank)),
            }));
        }
    }

    let mut soldiers: Vec<(u32, u32)> = sm
        .send_all_info_events()
        .into_iter()
        .filter_map(|ev| match ev {
            SoldierEvent::SoldierInfo { first, second } => Some((first, second)),
            SoldierEvent::EntityRemoved { .. } => None,
        })
        .collect();
    soldiers.sort_by_key(|&(sid, _)| sid);
    for (sid, pid) in soldiers {
        out.push(GraphwarEvent::SoldierInfo(SoldierInfoEvent {
            soldier_id: i64::from(sid),
            player_id: i64::from(pid),
        }));
        if let Some(team) = teams.get_team(sid) {
            out.push(GraphwarEvent::TeamInfo(TeamInfoEvent {
                entity_id: i64::from(sid),
                team: match team {
                    GraphwarTeam::Team1 => "Team1",
                    GraphwarTeam::Team2 => "Team2",
                }
                .to_string(),
            }));
        }
        let alive_byte = life.get_alive(sid);
        if alive_byte != crate::graphwar_life_manager::MISSING_STATE {
            out.push(GraphwarEvent::LifeInfo(LifeInfoEvent {
                entity_id: i64::from(sid),
                alive: crate::graphwar_life_manager::is_alive_byte(alive_byte),
            }));
        }
        if let Some(eff) = ee.get_entity_effect(sid) {
            out.push(GraphwarEvent::EntityEffectInfo(EntityEffectInfoEvent {
                entity_id: i64::from(sid),
                effect_type: eff.name().to_string(),
            }));
        }
    }

    let mut targets: Vec<u32> = tgt.targets().collect();
    targets.sort_unstable();
    for tid in targets {
        out.push(GraphwarEvent::TargetInfo(TargetInfoEvent {
            target_id: i64::from(tid),
        }));
        if let Some(team) = teams.get_team(tid) {
            out.push(GraphwarEvent::TeamInfo(TeamInfoEvent {
                entity_id: i64::from(tid),
                team: match team {
                    GraphwarTeam::Team1 => "Team1",
                    GraphwarTeam::Team2 => "Team2",
                }
                .to_string(),
            }));
        }
        let alive_byte = life.get_alive(tid);
        if alive_byte != crate::graphwar_life_manager::MISSING_STATE {
            out.push(GraphwarEvent::LifeInfo(LifeInfoEvent {
                entity_id: i64::from(tid),
                alive: crate::graphwar_life_manager::is_alive_byte(alive_byte),
            }));
        }
        if let Some(eff) = ee.get_entity_effect(tid) {
            out.push(GraphwarEvent::EntityEffectInfo(EntityEffectInfoEvent {
                entity_id: i64::from(tid),
                effect_type: eff.name().to_string(),
            }));
        }
    }

    if !obstacle_list.is_empty() {
        out.push(GraphwarEvent::ClearObstacles(ClearObstaclesEvent {}));
        for o in obstacle_list {
            out.push(GraphwarEvent::AddObstacle(AddObstacleEvent {
                pos_x: o.x,
                pos_y: o.y,
                radius: o.r,
            }));
        }
    }

    for (eid, coords) in pos.positions_sorted() {
        out.push(GraphwarEvent::PosInfo(PosInfoEvent {
            entity_id: i64::from(eid),
            pos_x: coords[0],
            pos_y: coords[1],
            radius: coords[2],
        }));
    }

    if gsm.game_state() != GameState::Setup {
        let cur_players = tm.get_current_turn_players();
        let cur_soldiers = tm.get_current_turn_soldiers();
        for (p, s) in cur_players.into_iter().zip(cur_soldiers.into_iter()) {
            out.push(GraphwarEvent::TurnInfo(TurnInfoEvent {
                player_id: p,
                soldier_id: s,
            }));
        }
        let (eot_tick, _) = tm.end_of_turn_payload();
        out.push(GraphwarEvent::EndOfTurnInfo(EndOfTurnInfoEvent {
            end_of_turn_tick: i64::from(eot_tick),
            time_mode: mm.time_mode.as_str().to_string(),
        }));
    }

    out
}

/// 原版 `graphwar_game_server::game_server_thread`（独立自由函数，三平台反汇编恢复）。
///
/// 逐段语义（证据档：**观测/逐位**）：
/// 1. 按原版 20-manager 装配序构造并向 `GraphwarModuleContainer` 注册全部 20 个管理器
///    （`GraphwarTickHandler` 至 `GraphwarRankManager`，`GraphwarGameStateManager` 侧 `is_server = true`）；
/// 2. 构造 `GameServerData` 并注册全部 9 条 `ROOM_INFO_UPDATE_EVENTS`；
/// 3. 绑定非阻塞 TCP 监听套接字，向 `port_tx` 发送 `Ok(port)`（失败则发送 `Err` 并退出）；
/// 4. 60 Hz 主循环（`while running`）：
///    - 接受新 TCP 连接并通过 `ModuleContainerClientRemoteHost` 分派全部 25 种 C2S 请求，
///      将完整载荷 S2C 事件经非阻塞写缓冲广播给全部已握手客户端；
///    - 检查 `GraphwarTickHandler::get_time_to_tick()`：到期时推进 `tick()`、驱动障碍/生命/特效/
///      回合触发器与超时自动开火、泵送事件、每 300 tick（5 秒）执行周期检查；
///    - 未到期时排空全部控制命令：`"stop"`（置 `running = false`）、`"level_..."`（分派
///      `GraphwarLevelManager::execute_setup_level` + 关卡布阵与开局）、`"name_..."`（更新默认房名并广播
///      `GameNameInfo`）、`"reset_modes"`（复位模式/回合/时钟/状态/锁位）；
/// 5. 退出循环后记录 `SERVER_STOP_LOG_MSG`，调用 `remove_all_players` 并最后泵一次事件队列完成收尾。
pub fn game_server_thread(
    config: ServerThreadConfig,
    channels: ServerThreadChannels,
) -> ServerThreadSummary {
    game_server_thread_inner(config, channels, None)
}

fn game_server_thread_inner(
    config: ServerThreadConfig,
    channels: ServerThreadChannels,
    bound_addr_slot: Option<Arc<Mutex<Option<std::net::SocketAddr>>>>,
) -> ServerThreadSummary {
    use crate::events::Event;
    use crate::graphwar_ban_list::GraphwarBanList;
    use crate::graphwar_color_manager::{GraphwarColorManager, SeqRng};
    use crate::graphwar_effect_manager::GraphwarEffectManager;
    use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
    use crate::graphwar_event::{GraphwarEvent, TickReplyEvent};
    use crate::graphwar_event_queue::{GraphwarEventQueue, QueuedEvent};
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_game_state_manager::{time_mode_turn_ticks, TickTrigger};
    use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
    use crate::graphwar_level_generator::Obstacle;
    use crate::graphwar_life_manager::{is_alive_byte, LifeState};
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use crate::graphwar_name_manager::GraphwarNameManager;
    use crate::graphwar_obstacle_manager::ObstacleTable;
    use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use crate::graphwar_rank_manager::GraphwarRankManager;
    use crate::graphwar_remote_event_handler::{
        queued_event_to_graphwar_event, ClientQueuedRemoteEvent, ModuleContainerClientRemoteHost,
    };
    use crate::graphwar_server_connection_handler::GraphwarServerConnectionHandler;
    use crate::graphwar_soldier_manager::SoldierTable;
    use crate::graphwar_target_manager::GraphwarTargetManager;
    use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
    use crate::graphwar_tick_handler::{GraphwarTickHandler, NANOS_PER_SECOND, NANOS_PER_TICK};
    use crate::graphwar_turn_manager::{life_state_of, TurnMode};
    use std::time::Duration;

    // 1. 绑定非阻塞 TCP 监听套接字（原版在构造 ServerConnectionHandler 时执行）
    let bind_res = TcpListener::bind(&config.bind_addr).or_else(|err| {
        if config.fallback_ipv4 && config.bind_addr == SERVER_DEFAULT_BIND_ADDR {
            TcpListener::bind("0.0.0.0:0")
        } else {
            Err(err)
        }
    });
    let listener = match bind_res {
        Ok(l) => l,
        Err(e) => {
            let msg = format!("{SERVER_BIND_FAILED_PREFIX}{e}");
            let _ = channels.port_tx.send(Err(msg));
            let final_room_info = channels
                .room_info
                .lock()
                .map(|g| g.clone())
                .unwrap_or_default();
            return ServerThreadSummary {
                bound_port: None,
                bound_addr: None,
                assembled_managers: 0,
                room_info_subscriptions: 0,
                ticks_executed: 0,
                periodic_checks: 0,
                commands_handled: Vec::new(),
                last_level: None,
                removed_players_on_shutdown: 0,
                accepted_connections: 0,
                stop_log: String::new(),
                final_room_info,
            };
        }
    };
    let local_addr = listener
        .local_addr()
        .expect("bound TcpListener must have local_addr");
    let local_port = local_addr.port();
    if let Some(slot) = &bound_addr_slot {
        if let Ok(mut guard) = slot.lock() {
            *guard = Some(local_addr);
        }
    }
    listener
        .set_nonblocking(true)
        .expect(SERVER_NONBLOCKING_ERR_MSG);

    // 2. 装配 20 个原版管理器进 GraphwarModuleContainer（顺序严格对齐 SERVER_MANAGER_NAMES）
    let event_queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    let weak_modules = Rc::downgrade(&modules);

    let tick_handler = Rc::new(RefCell::new(GraphwarTickHandler::new(0, 0)));
    let ban_list = Rc::new(RefCell::new(GraphwarBanList::new()));
    let server_conn_handler = Rc::new(RefCell::new(GraphwarServerConnectionHandler::default()));
    let player_manager = Rc::new(RefCell::new(GraphwarPlayerManager::new()));
    let soldier_manager = Rc::new(RefCell::new(SoldierTable::new()));
    let plane_pos_manager = GraphwarPlanePosManager::new(Rc::clone(&event_queue));
    let initial_room = RoomState {
        room_name: config.room_name.clone(),
        game_state: "Setup".into(),
        axis_mode: "EveryUnit".into(),
        function_mode: "NormalFunction".into(),
        turn_mode: "SequentialTurns".into(),
        time_mode: "Timer1m".into(),
    };
    let game_state_manager = Rc::new(RefCell::new(GraphwarGameStateManager::new(
        initial_room,
        Vec::new(),
        Vec::new(),
        (0, 0),
    )));
    let function_manager =
        GraphwarFunctionManager::new(Rc::clone(&event_queue), weak_modules.clone());
    let target_manager = Rc::new(RefCell::new(GraphwarTargetManager::new()));
    let team_manager = Rc::new(RefCell::new(GraphwarTeamManager::new()));
    let life_manager = Rc::new(RefCell::new(LifeState::new()));
    let obstacle_manager = Rc::new(RefCell::new(ObstacleTable::new()));
    let turn_manager = Rc::new(RefCell::new(TurnManager::new()));
    let effect_manager = Rc::new(RefCell::new(GraphwarEffectManager::new()));
    let mode_manager = Rc::new(RefCell::new(GraphwarModeManager::new(
        AxisMode::EveryUnit,
        FunctionMode::NormalFunction,
        TimeMode::Timer1m,
    )));
    let graphics_manager = Rc::new(RefCell::new(GraphwarGraphicsManager::new()));
    let entity_effect_manager = Rc::new(RefCell::new(GraphwarEntityEffectManager::new()));
    let name_manager = Rc::new(RefCell::new(GraphwarNameManager::new()));
    let color_manager = Rc::new(RefCell::new(GraphwarColorManager::new()));
    let rank_manager = Rc::new(RefCell::new(GraphwarRankManager::new()));

    {
        let mut container = modules.borrow_mut();
        container.add_module(Rc::clone(&tick_handler));
        container.add_module(Rc::clone(&ban_list));
        container.add_module(Rc::clone(&server_conn_handler));
        container.add_module(Rc::clone(&player_manager));
        container.add_module(Rc::clone(&soldier_manager));
        container.add_module(Rc::clone(&plane_pos_manager));
        container.add_module(Rc::clone(&game_state_manager));
        container.add_module(Rc::clone(&function_manager));
        container.add_module(Rc::clone(&target_manager));
        container.add_module(Rc::clone(&team_manager));
        container.add_module(Rc::clone(&life_manager));
        container.add_module(Rc::clone(&obstacle_manager));
        container.add_module(Rc::clone(&turn_manager));
        container.add_module(Rc::clone(&effect_manager));
        container.add_module(Rc::clone(&mode_manager));
        container.add_module(Rc::clone(&graphics_manager));
        container.add_module(Rc::clone(&entity_effect_manager));
        container.add_module(Rc::clone(&name_manager));
        container.add_module(Rc::clone(&color_manager));
        container.add_module(Rc::clone(&rank_manager));
    }
    let assembled_managers = modules.borrow().len();

    let mut client_remote_host =
        ModuleContainerClientRemoteHost::new(Rc::clone(&event_queue), weak_modules.clone())
            .with_live_lifecycle(true);
    client_remote_host.set_level_rng_seed(config.seed);
    client_remote_host.gsm_bits_mut().is_server = true;
    client_remote_host.gsm_bits_mut().winner = 3;

    // 3. 初始化 GameServerData + 订阅 9 条房间信息更新事件 + 汇报本地端口
    {
        let mut st = channels
            .room_state
            .lock()
            .expect("RoomInfoState mutex poisoned");
        st.local_port = local_port;
        st.manager_bytes = client_remote_host.gsm_bits().clone();
    }
    let mut server_data = GameServerData::new(
        Rc::clone(&modules),
        Arc::clone(&channels.room_state),
        Arc::clone(&channels.room_info),
    );
    let room_info_update = server_data.subscribe_to_room_info_updates();
    let _ = server_data.event_handler.subscribe_to_event("tick_event");
    let _ = server_data
        .event_handler
        .subscribe_to_event("new_connection_event");
    let _ = server_data
        .event_handler
        .subscribe_to_event("connection_removed_event");
    room_info_update.call();

    let _ = channels.port_tx.send(Ok(local_port));

    // 4. 60 Hz 主循环
    let mut running = true;
    let mut default_name = config.room_name.clone();
    let mut ticks_executed: u32 = 0;
    let mut periodic_checks: u32 = 0;
    let mut commands_handled: Vec<String> = Vec::new();
    let mut last_level: Option<String> = None;
    let mut rng = ChaCha12::from_seed(&config.seed);
    let mut level_color_rng = SeqRng::default();
    let mut current_obstacles: Vec<Obstacle> = Vec::new();
    let mut bot_records: Vec<(u32, u32, u32)> = Vec::new();
    let mut next_entity_id: u32 = 100;
    let mut next_connection_id: u32 = 1;
    let mut accepted_connections: u32 = 0;
    let mut peers: Vec<LiveTcpPeer> = Vec::new();
    let mut virtual_nanos: u64 = 0;
    let sleep_cap = Duration::from_millis(config.max_sleep_ms.max(1));

    let drain_events = |queue: &Rc<RefCell<GraphwarEventQueue>>,
                        handler: &mut GraphwarEventHandler,
                        update: &RoomInfoUpdate,
                        state_slot: &Arc<Mutex<RoomInfoState>>,
                        remote_host: &mut ModuleContainerClientRemoteHost,
                        peers: &mut Vec<LiveTcpPeer>,
                        obstacles_cache: &mut Vec<Obstacle>,
                        bots_cache: &mut Vec<(u32, u32, u32)>,
                        game_state_manager: &Rc<RefCell<GraphwarGameStateManager>>,
                        effect_manager: &Rc<RefCell<GraphwarEffectManager>>,
                        tick_handler: &Rc<RefCell<GraphwarTickHandler>>,
                        player_manager: &Rc<RefCell<GraphwarPlayerManager>>,
                        soldier_manager: &Rc<RefCell<SoldierTable>>,
                        target_manager: &Rc<RefCell<GraphwarTargetManager>>,
                        team_manager: &Rc<RefCell<GraphwarTeamManager>>,
                        plane_pos_manager: &Rc<RefCell<GraphwarPlanePosManager>>,
                        life_manager: &Rc<RefCell<LifeState>>,
                        graphics_manager: &Rc<RefCell<GraphwarGraphicsManager>>,
                        entity_effect_manager: &Rc<RefCell<GraphwarEntityEffectManager>>,
                        name_manager: &Rc<RefCell<GraphwarNameManager>>,
                        color_manager: &Rc<RefCell<GraphwarColorManager>>,
                        rank_manager: &Rc<RefCell<GraphwarRankManager>>,
                        turn_manager: &Rc<RefCell<TurnManager>>| {
        let mut all_tags = Vec::new();
        loop {
            let entries = queue.borrow_mut().drain_entries();
            if entries.is_empty() {
                break;
            }
            let mut removed_ids = Vec::new();
            for entry in entries {
                all_tags.push(entry.event());
                match &entry {
                    QueuedEvent::ClearObstacles => obstacles_cache.clear(),
                    QueuedEvent::AddObstacle {
                        pos_x,
                        pos_y,
                        radius,
                    } => {
                        obstacles_cache.push(Obstacle {
                            x: *pos_x,
                            y: *pos_y,
                            r: *radius,
                        });
                    }
                    QueuedEvent::BotAdded {
                        connection_id,
                        player_id,
                        level,
                    } => {
                        bots_cache.retain(|&(_, pid, _)| pid != *player_id);
                        bots_cache.push((*connection_id, *player_id, *level));
                    }
                    QueuedEvent::EntityRemoved { entity_id } => {
                        bots_cache.retain(|&(_, pid, _)| pid != *entity_id);
                        removed_ids.push(*entity_id);
                    }
                    _ => {}
                }
                if server_should_broadcast(&entry) {
                    if let Some(wire_ev) = queued_event_to_graphwar_event(&entry) {
                        for peer in peers.iter_mut() {
                            if peer.handshaked {
                                peer.queue_graphwar_event(&wire_ev);
                            }
                        }
                    }
                }
            }
            for entity_id in removed_ids {
                let current_tick = tick_handler.borrow().current_tick;
                let auto_fire = fanout_server_entity_removed(
                    entity_id,
                    remote_host.gsm_bits_mut(),
                    game_state_manager,
                    effect_manager,
                    current_tick,
                    player_manager,
                    soldier_manager,
                    target_manager,
                    team_manager,
                    plane_pos_manager,
                    life_manager,
                    graphics_manager,
                    entity_effect_manager,
                    name_manager,
                    color_manager,
                    rank_manager,
                    turn_manager,
                    queue,
                );
                if auto_fire {
                    let _ = remote_host.execute_fire_functions();
                }
            }
        }
        if all_tags.is_empty() {
            return;
        }
        let delivered = handler.process_events(all_tags);
        let touches_room_info = delivered.iter().any(|ev| {
            matches!(
                ev,
                Event::GameNameInfo
                    | Event::PlayerInfo
                    | Event::GameStateInfo
                    | Event::AxisModeInfo
                    | Event::FunctionModeInfo
                    | Event::TurnModeInfo
                    | Event::TimeModeInfo
                    | Event::EntityRemoved
                    | Event::LockInfo
            )
        });
        if touches_room_info {
            if let Ok(mut st) = state_slot.lock() {
                st.manager_bytes = remote_host.gsm_bits().clone();
            }
            update.call();
        }
    };

    while running {
        // 4a. 接受新到达的非阻塞 TCP 客户端连接
        loop {
            match listener.accept() {
                Ok((stream, _peer_addr)) => {
                    let _ = stream.set_nonblocking(true);
                    let cid = next_connection_id;
                    next_connection_id = next_connection_id.wrapping_add(1);
                    accepted_connections = accepted_connections.wrapping_add(1);
                    peers.push(LiveTcpPeer {
                        connection_id: cid,
                        stream,
                        read_buf: Vec::new(),
                        write_buf: Vec::new(),
                        handshaked: false,
                    });
                }
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => break,
                Err(_) => break,
            }
        }

        // 4b. 轮询已连接 TCP 客户端的入站 GraphwarEvent 帧
        let mut disconnected_indices = Vec::new();
        let peer_count = peers.len();
        for idx in 0..peer_count {
            let (events, closed) = try_drain_peer_events(&mut peers[idx]);
            let peer_cid = peers[idx].connection_id;
            let mut drop_peer = false;
            for ev in events {
                match ev {
                    GraphwarEvent::TickRequest(_) => {
                        let cur_tick = i64::from(tick_handler.borrow().current_tick);
                        peers[idx].queue_graphwar_event(&GraphwarEvent::TickReply(
                            TickReplyEvent {
                                current_tick: cur_tick,
                            },
                        ));
                    }
                    GraphwarEvent::NewConnectionRequest(_) => {
                        let prev_pushed = client_remote_host.pushed_client_events.len();
                        let _ = client_remote_host.dispatch_graphwar_event(peer_cid, ev);
                        let pushed_slice =
                            client_remote_host.pushed_client_events[prev_pushed..].to_vec();
                        // 消费刚才由 NewConnectionRequest 压入的队列事件，避免向旧客户端重复广播。
                        let _ = event_queue.borrow_mut().drain_entries();

                        let rejected = pushed_slice.iter().find_map(|e| match e {
                            ClientQueuedRemoteEvent::ConnectionRemoved {
                                connection_id,
                                reason,
                            } if *connection_id == peer_cid => Some(reason.clone()),
                            _ => None,
                        });
                        if let Some(reason) = rejected {
                            peers[idx].queue_graphwar_event(&GraphwarEvent::ConnectionRemoved(
                                crate::graphwar_event::ConnectionRemovedEvent {
                                    connection_id: i64::from(peer_cid),
                                    reason,
                                },
                            ));
                            let _ = peers[idx].flush_writes();
                            drop_peer = true;
                            break;
                        }

                        // 战役首连允许在预加载关卡后接入；联机房间走原版 handle_server_new_connection 门控。
                        let preloaded_campaign_first =
                            last_level.is_some() && peers.len() == 1 && !peers[idx].handshaked;
                        let accepted = if preloaded_campaign_first {
                            if !client_remote_host.gsm_bits().players.contains(&peer_cid) {
                                client_remote_host.gsm_bits_mut().players.push(peer_cid);
                            }
                            true
                        } else {
                            let evs = client_remote_host.handle_server_new_connection(peer_cid);
                            let _ = event_queue.borrow_mut().drain_entries();
                            !evs.contains(&Event::ConnectionRemoved)
                        };

                        if !accepted {
                            peers[idx].queue_graphwar_event(&GraphwarEvent::ConnectionRemoved(
                                crate::graphwar_event::ConnectionRemovedEvent {
                                    connection_id: i64::from(peer_cid),
                                    reason: None,
                                },
                            ));
                            let _ = peers[idx].flush_writes();
                            drop_peer = true;
                            break;
                        }

                        peers[idx].handshaked = true;
                        let snap = build_room_snapshot_events(
                            peer_cid,
                            &game_state_manager,
                            client_remote_host.gsm_bits(),
                            &mode_manager,
                            &turn_manager,
                            &player_manager,
                            &soldier_manager,
                            &target_manager,
                            &team_manager,
                            &color_manager,
                            &name_manager,
                            &graphics_manager,
                            &rank_manager,
                            &life_manager,
                            &entity_effect_manager,
                            &plane_pos_manager,
                            &current_obstacles,
                            &bot_records,
                        );
                        for snap_ev in &snap {
                            peers[idx].queue_graphwar_event(snap_ev);
                        }
                        // 向其它已握手连接广播新连接通知。
                        let join_notice = GraphwarEvent::NewConnection(
                            crate::graphwar_event::NewConnectionEvent {
                                connection_id: i64::from(peer_cid),
                            },
                        );
                        for (other_idx, other) in peers.iter_mut().enumerate() {
                            if other_idx != idx && other.handshaked {
                                other.queue_graphwar_event(&join_notice);
                            }
                        }
                    }
                    GraphwarEvent::ConnectionRemoved(_) => {
                        drop_peer = true;
                        break;
                    }
                    GraphwarEvent::SkinGraphicsRequest(ref req) => {
                        let eid = u32::try_from(req.entity_id).ok();
                        let gstr = req.graphics_str.clone();
                        let _ = client_remote_host.dispatch_graphwar_event(peer_cid, ev);
                        if let Some(entity_id) = eid {
                            if player_manager.borrow().connection_of(entity_id) == Some(peer_cid) {
                                let _ = client_remote_host
                                    .handle_server_skin_graphics_info(entity_id, &gstr);
                            }
                        }
                    }
                    GraphwarEvent::ChatMessageRequest(ref req) => {
                        let eid = u32::try_from(req.entity_id).ok();
                        let msg = req.message.clone();
                        let _ = client_remote_host.dispatch_graphwar_event(peer_cid, ev);
                        if eid == Some(peer_cid) {
                            let _ = client_remote_host.handle_server_chat_message(peer_cid, &msg);
                        }
                    }
                    other => {
                        let _ = client_remote_host.dispatch_graphwar_event(peer_cid, other);
                    }
                }
            }
            if (closed || drop_peer) && !disconnected_indices.contains(&idx) {
                disconnected_indices.push(idx);
            }
        }
        for idx in disconnected_indices.into_iter().rev() {
            let removed = peers.remove(idx);
            let _ = client_remote_host.handle_server_connection_removed(removed.connection_id);
        }

        drain_events(
            &event_queue,
            &mut server_data.event_handler,
            &room_info_update,
            &channels.room_state,
            &mut client_remote_host,
            &mut peers,
            &mut current_obstacles,
            &mut bot_records,
            &game_state_manager,
            &effect_manager,
            &tick_handler,
            &player_manager,
            &soldier_manager,
            &target_manager,
            &team_manager,
            &plane_pos_manager,
            &life_manager,
            &graphics_manager,
            &entity_effect_manager,
            &name_manager,
            &color_manager,
            &rank_manager,
            &turn_manager,
        );

        // 4c. 判断下一个 60 Hz tick 是否到期（nanos == NANOS_PER_SECOND 即原版 Option::None）
        if config.virtual_clock {
            virtual_nanos = virtual_nanos.saturating_add(u64::from(NANOS_PER_TICK) + 1);
            tick_handler.borrow_mut().set_clock_override(Some((
                virtual_nanos / u64::from(NANOS_PER_SECOND),
                (virtual_nanos % u64::from(NANOS_PER_SECOND)) as u32,
            )));
        }

        let time_to_tick = tick_handler.borrow().get_time_to_tick();
        let tick_due = time_to_tick.1 == NANOS_PER_SECOND;

        if tick_due {
            let current_tick = tick_handler.borrow_mut().tick();
            ticks_executed = ticks_executed.wrapping_add(1);
            for ev in tick_handler.borrow_mut().take_outbox() {
                event_queue.borrow_mut().add_event(ev);
            }

            // 推进受 tick 驱动的核心管理器（障碍延迟销毁、延迟死亡、特效、回合触发器）
            let destroyed_now = obstacle_manager
                .borrow_mut()
                .handle_tick_event(Event::TickEvent.wire_tag(), current_tick)
                .unwrap_or_default();
            let _ = obstacle_manager.borrow_mut().take_outbox();
            for (hx, hy) in destroyed_now {
                event_queue
                    .borrow_mut()
                    .add_payload_event(QueuedEvent::DestroyObstacle {
                        pos_x: hx,
                        pos_y: hy,
                        radius: 0.5,
                    });
            }

            let killed_now = life_manager.borrow_mut().handle_tick(current_tick);
            let _ = life_manager.borrow_mut().take_outbox();
            for entity_id in killed_now {
                event_queue
                    .borrow_mut()
                    .add_payload_event(QueuedEvent::LifeInfo {
                        entity_id,
                        alive: false,
                    });
            }

            let _ = effect_manager.borrow_mut().tick(current_tick);

            let (eot_tick, eot_mode) = turn_manager.borrow().end_of_turn_payload();
            let end_of_turn_opt = (eot_mode == 1).then_some(eot_tick);
            let step = game_state_manager.borrow_mut().handle_tick_segments(
                client_remote_host.gsm_bits_mut(),
                current_tick,
                end_of_turn_opt,
            );
            let _ = game_state_manager.borrow_mut().take_outbox();

            if step.returned_to_setup {
                event_queue
                    .borrow_mut()
                    .add_payload_event(QueuedEvent::GameStateInfo {
                        game_state: GameState::Setup.as_str().to_string(),
                    });
            }

            if step.fired_triggers.contains(&TickTrigger::EndTurn) {
                let alive_teams = {
                    let life = life_manager.borrow();
                    let teams = team_manager.borrow();
                    let mut t1 = false;
                    let mut t2 = false;
                    for eid in life.get_all_entities() {
                        if is_alive_byte(life.get_alive(eid)) {
                            match teams.get_team(eid) {
                                Some(GraphwarTeam::Team1) => t1 = true,
                                Some(GraphwarTeam::Team2) => t2 = true,
                                None => {}
                            }
                        }
                    }
                    (t1, t2)
                };

                let outcome = {
                    let mut gsm = game_state_manager.borrow_mut();
                    let tgt = target_manager.borrow();
                    let mut life = life_manager.borrow_mut();
                    let out = gsm.execute_end_turn_trigger(
                        client_remote_host.gsm_bits_mut(),
                        &tgt,
                        &mut life,
                        alive_teams,
                        current_tick,
                        &[],
                    );
                    let _ = gsm.take_outbox();
                    out
                };

                event_queue
                    .borrow_mut()
                    .add_payload_event(QueuedEvent::TurnCountInfo {
                        turn_count: outcome.turn_count,
                    });

                if outcome.ended {
                    if last_level.is_some() {
                        client_remote_host.gsm_bits_mut().return_to_setup_tick = None;
                    }
                    event_queue
                        .borrow_mut()
                        .add_payload_event(QueuedEvent::GameStateInfo {
                            game_state: GameState::EndingGame.as_str().to_string(),
                        });
                } else {
                    for tid in outcome.reset_targets {
                        event_queue
                            .borrow_mut()
                            .add_payload_event(QueuedEvent::LifeInfo {
                                entity_id: tid,
                                alive: true,
                            });
                    }

                    // 推进到下一回合的存活射手并广播 TurnInfo / EndOfTurnInfo / GameStateInfo
                    let mut announced: Vec<(u32, u32)> = Vec::new();
                    {
                        let mut tm = turn_manager.borrow_mut();
                        let life = life_manager.borrow();
                        let order: Vec<i64> = {
                            let reg = tm.registered_order();
                            if reg.is_empty() {
                                tm.turn_order().to_vec()
                            } else {
                                reg.to_vec()
                            }
                        };
                        match tm.get_turn_mode() {
                            TurnMode::SequentialTurns => {
                                if !order.is_empty() {
                                    let cur_idx = tm
                                        .current_player()
                                        .and_then(|cp| order.iter().position(|&p| p == cp))
                                        .unwrap_or(order.len() - 1);
                                    for step_off in 1..=order.len() {
                                        let pid = order[(cur_idx + step_off) % order.len()];
                                        if let Some(sid) = tm.next_shooter(pid, life_state_of(&life)) {
                                            tm.set_turn(pid, sid);
                                            let _ = tm.take_outbox();
                                            announced.push((pid as u32, sid as u32));
                                            break;
                                        }
                                    }
                                }
                            }
                            TurnMode::SimultaneousTurns => {
                                for pid in order {
                                    if let Some(sid) = tm.next_shooter(pid, life_state_of(&life)) {
                                        tm.set_turn(pid, sid);
                                        let _ = tm.take_outbox();
                                        announced.push((pid as u32, sid as u32));
                                    }
                                }
                            }
                        }
                        let mode_time = mode_manager.borrow().time_mode;
                        let deadline = time_mode_turn_ticks(mode_time)
                            .map(|d| current_tick.wrapping_add(d));
                        match deadline {
                            Some(d) => tm.set_end_of_turn_tick(1, d),
                            None => tm.set_end_of_turn_tick(0, 0),
                        }
                        let _ = tm.take_outbox();
                    }

                    let pending_soldiers: Vec<u32> = announced.iter().map(|&(_, s)| s).collect();
                    client_remote_host.gsm_bits_mut().pending_fire = pending_soldiers;

                    for (pid, sid) in announced {
                        event_queue
                            .borrow_mut()
                            .add_payload_event(QueuedEvent::TurnInfo {
                                player_id: pid,
                                soldier_id: sid,
                            });
                    }
                    let mode_time = mode_manager.borrow().time_mode;
                    let (new_eot, _) = turn_manager.borrow().end_of_turn_payload();
                    event_queue
                        .borrow_mut()
                        .add_payload_event(QueuedEvent::EndOfTurnInfo {
                            end_of_turn_tick: new_eot,
                            time_mode: mode_time.as_str().to_string(),
                        });
                    event_queue
                        .borrow_mut()
                        .add_payload_event(QueuedEvent::GameStateInfo {
                            game_state: GameState::WaitingForFunctions.as_str().to_string(),
                        });
                }
            }

            if step.auto_fire {
                let _ = client_remote_host.execute_fire_functions();
            }

            drain_events(
                &event_queue,
                &mut server_data.event_handler,
                &room_info_update,
                &channels.room_state,
                &mut client_remote_host,
                &mut peers,
                &mut current_obstacles,
                &mut bot_records,
                &game_state_manager,
                &effect_manager,
                &tick_handler,
                &player_manager,
                &soldier_manager,
                &target_manager,
                &team_manager,
                &plane_pos_manager,
                &life_manager,
                &graphics_manager,
                &entity_effect_manager,
                &name_manager,
                &color_manager,
                &rank_manager,
                &turn_manager,
            );

            // 每 300 tick（5 秒）执行一次周期维护检查
            if current_tick % SERVER_PERIODIC_TICK_MODULO == 0 {
                periodic_checks = periodic_checks.wrapping_add(1);
                if let Ok(mut st) = channels.room_state.lock() {
                    st.manager_bytes = client_remote_host.gsm_bits().clone();
                }
                room_info_update.call();
            }

            if config.virtual_clock {
                while let Ok(item) = channels.inbound.try_recv() {
                    if let RxTxData::Text(cmd) = item {
                        handle_server_control_command(
                            &cmd,
                            &mut running,
                            &mut default_name,
                            &mut commands_handled,
                            &mut last_level,
                            &peers,
                            &mut next_entity_id,
                            &mut rng,
                            &mut level_color_rng,
                            &mut client_remote_host,
                            &game_state_manager,
                            &player_manager,
                            &team_manager,
                            &color_manager,
                            &soldier_manager,
                            &target_manager,
                            &life_manager,
                            &entity_effect_manager,
                            &obstacle_manager,
                            &plane_pos_manager,
                            &mode_manager,
                            &turn_manager,
                            &tick_handler,
                            &event_queue,
                            &channels.outbound,
                        );
                    }
                }
                drain_events(
                    &event_queue,
                    &mut server_data.event_handler,
                    &room_info_update,
                    &channels.room_state,
                    &mut client_remote_host,
                    &mut peers,
                    &mut current_obstacles,
                    &mut bot_records,
                    &game_state_manager,
                    &effect_manager,
                    &tick_handler,
                    &player_manager,
                    &soldier_manager,
                    &target_manager,
                    &team_manager,
                    &plane_pos_manager,
                    &life_manager,
                    &graphics_manager,
                    &entity_effect_manager,
                    &name_manager,
                    &color_manager,
                    &rank_manager,
                    &turn_manager,
                );
            }

            if config.max_ticks.is_some_and(|limit| ticks_executed >= limit) {
                running = false;
            }
        } else {
            // 未到期分支：排空全部控制命令（"stop" / "level_..." / "name_..." / "reset_modes"）
            while let Ok(item) = channels.inbound.try_recv() {
                if let RxTxData::Text(cmd) = item {
                    handle_server_control_command(
                        &cmd,
                        &mut running,
                        &mut default_name,
                        &mut commands_handled,
                        &mut last_level,
                        &peers,
                        &mut next_entity_id,
                        &mut rng,
                        &mut level_color_rng,
                        &mut client_remote_host,
                        &game_state_manager,
                        &player_manager,
                        &team_manager,
                        &color_manager,
                        &soldier_manager,
                        &target_manager,
                        &life_manager,
                        &entity_effect_manager,
                        &obstacle_manager,
                        &plane_pos_manager,
                        &mode_manager,
                        &turn_manager,
                        &tick_handler,
                        &event_queue,
                        &channels.outbound,
                    );
                }
            }
            drain_events(
                &event_queue,
                &mut server_data.event_handler,
                &room_info_update,
                &channels.room_state,
                &mut client_remote_host,
                &mut peers,
                &mut current_obstacles,
                &mut bot_records,
                &game_state_manager,
                &effect_manager,
                &tick_handler,
                &player_manager,
                &soldier_manager,
                &target_manager,
                &team_manager,
                &plane_pos_manager,
                &life_manager,
                &graphics_manager,
                &entity_effect_manager,
                &name_manager,
                &color_manager,
                &rank_manager,
                &turn_manager,
            );

            // 冲刷所有待发送 TCP 帧
            let mut broken_peers = Vec::new();
            for (idx, peer) in peers.iter_mut().enumerate() {
                if !peer.flush_writes() {
                    broken_peers.push(idx);
                }
            }
            for idx in broken_peers.into_iter().rev() {
                let removed = peers.remove(idx);
                let _ = client_remote_host.handle_server_connection_removed(removed.connection_id);
            }

            if !running {
                break;
            }

            // 再次查询剩余等待时间并按需休眠
            let (secs, nanos) = tick_handler.borrow().get_time_to_tick();
            if nanos != NANOS_PER_SECOND {
                let wait = Duration::new(secs, nanos).min(sleep_cap);
                if !wait.is_zero() {
                    std::thread::sleep(wait);
                }
            }
        }

        // 在 tick 分支末尾同样冲刷写缓冲
        for peer in &mut peers {
            let _ = peer.flush_writes();
        }
    }

    // 5. 优雅停机：记录停止日志、调用 remove_all_players、最后泵一次事件并刷新房间信息
    let removed = game_state_manager
        .borrow_mut()
        .remove_all_players(client_remote_host.gsm_bits_mut(), &player_manager.borrow());
    let removed_players_on_shutdown = removed.len();
    for ev in removed {
        event_queue.borrow_mut().add_event(ev);
    }
    drain_events(
        &event_queue,
        &mut server_data.event_handler,
        &room_info_update,
        &channels.room_state,
        &mut client_remote_host,
        &mut peers,
        &mut current_obstacles,
        &mut bot_records,
        &game_state_manager,
        &effect_manager,
        &tick_handler,
        &player_manager,
        &soldier_manager,
        &target_manager,
        &team_manager,
        &plane_pos_manager,
        &life_manager,
        &graphics_manager,
        &entity_effect_manager,
        &name_manager,
        &color_manager,
        &rank_manager,
        &turn_manager,
    );
    let _ = channels
        .outbound
        .send(RxTxData::Text(SERVER_STOP_LOG_MSG.to_string()));
    let final_room_info = channels
        .room_info
        .lock()
        .map(|g| g.clone())
        .unwrap_or_default();

    ServerThreadSummary {
        bound_port: Some(local_port),
        bound_addr: Some(local_addr),
        assembled_managers,
        room_info_subscriptions: ROOM_INFO_UPDATE_EVENTS.len(),
        ticks_executed,
        periodic_checks,
        commands_handled,
        last_level,
        removed_players_on_shutdown,
        accepted_connections,
        stop_log: SERVER_STOP_LOG_MSG.to_string(),
        final_room_info,
    }
}

#[allow(clippy::too_many_arguments)]
fn handle_server_control_command(
    cmd: &str,
    running: &mut bool,
    default_name: &mut String,
    commands_handled: &mut Vec<String>,
    last_level: &mut Option<String>,
    peers: &[LiveTcpPeer],
    next_entity_id: &mut u32,
    rng: &mut ChaCha12,
    color_rng: &mut crate::graphwar_color_manager::SeqRng,
    client_remote_host: &mut crate::graphwar_remote_event_handler::ModuleContainerClientRemoteHost,
    game_state_manager: &Rc<RefCell<GraphwarGameStateManager>>,
    player_manager: &Rc<RefCell<crate::graphwar_player_manager::GraphwarPlayerManager>>,
    team_manager: &Rc<RefCell<crate::graphwar_team_manager::GraphwarTeamManager>>,
    color_manager: &Rc<RefCell<crate::graphwar_color_manager::GraphwarColorManager>>,
    soldier_manager: &Rc<RefCell<crate::graphwar_soldier_manager::SoldierTable>>,
    target_manager: &Rc<RefCell<crate::graphwar_target_manager::GraphwarTargetManager>>,
    life_manager: &Rc<RefCell<crate::graphwar_life_manager::LifeState>>,
    entity_effect_manager: &Rc<
        RefCell<crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager>,
    >,
    obstacle_manager: &Rc<RefCell<crate::graphwar_obstacle_manager::ObstacleTable>>,
    plane_pos_manager: &Rc<RefCell<crate::graphwar_plane_pos_manager::GraphwarPlanePosManager>>,
    mode_manager: &Rc<RefCell<GraphwarModeManager>>,
    turn_manager: &Rc<RefCell<TurnManager>>,
    tick_handler: &Rc<RefCell<crate::graphwar_tick_handler::GraphwarTickHandler>>,
    event_queue: &Rc<RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
    outbound: &mpsc::Sender<RxTxData>,
) {
    use crate::events::Event;
    use crate::graphwar_event_queue::QueuedEvent;
    use crate::graphwar_level_generator::{GraphwarLevelGenerator, Obstacle};
    use crate::graphwar_level_manager::{generate_obstacles, GraphwarLevelManager};
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use crate::graphwar_path_calculator::GraphwarPathCalculator;
    use crate::graphwar_team_manager::GraphwarTeam;
    use crate::graphwar_turn_manager::TurnMode;

    commands_handled.push(cmd.to_string());

    if cmd == SERVER_STOP_CMD {
        *running = false;
        return;
    }

    if cmd.starts_with(SERVER_LEVEL_PREFIX) {
        let first_conn_id = peers.first().map_or(1, |p| p.connection_id);
        let human_pid = *next_entity_id;
        *next_entity_id = next_entity_id.wrapping_add(1);
        let mut next_rng = || rng.next_u64();
        let exec = GraphwarLevelManager::execute_setup_level(
            cmd,
            first_conn_id,
            human_pid,
            next_entity_id,
            &mut game_state_manager.borrow_mut(),
            client_remote_host.gsm_bits_mut(),
            &mut player_manager.borrow_mut(),
            &mut team_manager.borrow_mut(),
            &mut soldier_manager.borrow_mut(),
            &mut target_manager.borrow_mut(),
            &mut life_manager.borrow_mut(),
            &mut entity_effect_manager.borrow_mut(),
            &mut mode_manager.borrow_mut(),
            &mut turn_manager.borrow_mut(),
            &mut next_rng,
        );
        if let Some(done) = exec {
            // 为人类与（若为对战关）机器人分配队伍颜色
            let human_color =
                color_manager
                    .borrow_mut()
                    .add_team_color(done.human_player_id, 0, color_rng);
            let _ = color_manager.borrow_mut().take_outbox();
            let bot_color = done.bot_player_id.map(|bpid| {
                let c = color_manager.borrow_mut().add_team_color(bpid, 1, color_rng);
                let _ = color_manager.borrow_mut().take_outbox();
                (bpid, c)
            });

            // 关卡地形与实体布阵（优先满足可达性检查，同时带重试上限以防死循环）
            let mut all_soldiers: Vec<u32> = done.human_soldier_ids.clone();
            all_soldiers.extend_from_slice(&done.bot_soldier_ids);
            all_soldiers.sort_unstable();
            let mut all_targets: Vec<u32> = done.target_ids.clone();
            all_targets.sort_unstable();

            let scratch_queue = Rc::new(RefCell::new(crate::graphwar_event_queue::GraphwarEventQueue::new()));
            let scratch_pos = crate::graphwar_plane_pos_manager::GraphwarPlanePosManager::new(scratch_queue);
            let mut final_obstacles: Vec<Obstacle> = done.obstacles.clone();
            let level_idx = done.config.index;
            let mut attempts: u32 = 0;
            {
                let teams = team_manager.borrow();
                let mut obs = obstacle_manager.borrow_mut();
                let scratch_ref = scratch_pos.borrow();
                let mut next_u64 = || rng.next_u64();
                let _ = GraphwarLevelGenerator.generate_level_custom(
                    &all_soldiers,
                    &all_targets,
                    &teams,
                    &scratch_ref,
                    &mut obs,
                    &mut next_u64,
                    |o_tbl, next| {
                        o_tbl.clear_obstacles();
                        let terrain = generate_obstacles(level_idx, next).unwrap_or_default();
                        for o in &terrain {
                            o_tbl.add_obstacle(o.x, o.y, o.r);
                        }
                        final_obstacles = terrain;
                    },
                    |pos, o_tbl| {
                        attempts += 1;
                        if attempts >= 24 {
                            return true;
                        }
                        let paths = GraphwarPathCalculator::calculate_paths(pos, o_tbl);
                        let team2_ids: Vec<u32> = all_soldiers
                            .iter()
                            .copied()
                            .filter(|&id| teams.get_team(id) == Some(GraphwarTeam::Team2))
                            .chain(all_targets.iter().copied())
                            .collect();
                        for &sid in &done.human_soldier_ids {
                            let Some(reach) = paths.get(&sid) else {
                                return false;
                            };
                            if team2_ids.iter().any(|other| !reach.contains(other)) {
                                return false;
                            }
                        }
                        true
                    },
                );
                let _ = obs.take_outbox();
            }

            let placed = scratch_pos.borrow().positions_sorted();
            {
                let pos_mgr = plane_pos_manager.borrow();
                pos_mgr
                    .data
                    .lock()
                    .expect("position data poisoned")
                    .positions
                    .clear();
                for &(eid, coords) in &placed {
                    pos_mgr.set_position(eid, coords);
                    let payload = QueuedEvent::PosInfo {
                        entity_id: eid,
                        pos_x: coords[0],
                        pos_y: coords[1],
                        radius: coords[2],
                    };
                    let mut q = event_queue.borrow_mut();
                    let _ = q.upgrade_last_tag_only(Event::PosInfo, payload);
                }
            }
            // 清掉 set_position 写入后按原版顺序补齐完整载荷事件流
            let _ = event_queue.borrow_mut().drain_entries();

            {
                let mut q = event_queue.borrow_mut();
                q.add_payload_event(QueuedEvent::GameNameInfo {
                    game_name: done.config.title.to_string(),
                });
                q.add_payload_event(QueuedEvent::AxisModeInfo {
                    axis_mode: done.config.modes.axis.as_str().to_string(),
                });
                q.add_payload_event(QueuedEvent::FunctionModeInfo {
                    function_mode: done.config.modes.function.as_str().to_string(),
                });
                q.add_payload_event(QueuedEvent::TurnModeInfo {
                    turn_mode: done.config.modes.turns.as_str().to_string(),
                });
                q.add_payload_event(QueuedEvent::TimeModeInfo {
                    time_mode: TimeMode::TimerInf.as_str().to_string(),
                });
                if let Some(lim) = done.config.turn_limit {
                    q.add_payload_event(QueuedEvent::TurnLimitInfo {
                        turn_limit: Some(lim),
                    });
                }

                // 人类玩家
                q.add_payload_event(QueuedEvent::PlayerInfo {
                    player_id: done.human_player_id,
                    connection_id: first_conn_id,
                });
                q.add_payload_event(QueuedEvent::TeamInfo {
                    entity_id: done.human_player_id,
                    team: "Team1".to_string(),
                });
                q.add_payload_event(QueuedEvent::ColorInfo {
                    entity_id: done.human_player_id,
                    r: human_color.color.r,
                    g: human_color.color.g,
                    b: human_color.color.b,
                });
                for &sid in &done.human_soldier_ids {
                    q.add_payload_event(QueuedEvent::SoldierInfo {
                        soldier_id: sid,
                        player_id: done.human_player_id,
                    });
                    q.add_payload_event(QueuedEvent::TeamInfo {
                        entity_id: sid,
                        team: "Team1".to_string(),
                    });
                    q.add_payload_event(QueuedEvent::LifeInfo {
                        entity_id: sid,
                        alive: true,
                    });
                    q.add_payload_event(QueuedEvent::EntityEffectInfo {
                        entity_id: sid,
                        effect_type: "DeathEffect".to_string(),
                    });
                }

                // 靶子
                for &tid in &done.target_ids {
                    q.add_payload_event(QueuedEvent::TargetInfo { target_id: tid });
                    q.add_payload_event(QueuedEvent::TeamInfo {
                        entity_id: tid,
                        team: "Team2".to_string(),
                    });
                    q.add_payload_event(QueuedEvent::LifeInfo {
                        entity_id: tid,
                        alive: true,
                    });
                    q.add_payload_event(QueuedEvent::EntityEffectInfo {
                        entity_id: tid,
                        effect_type: "SparkEffect".to_string(),
                    });
                }

                // 对战关 Bot（先发 BotAdded 再发 PlayerInfo，防止客户端把 Bot 当作本地人类玩家）
                if let (Some(bpid), Some(diff)) = (done.bot_player_id, done.config.bot_difficulty) {
                    q.add_payload_event(QueuedEvent::BotAdded {
                        connection_id: first_conn_id,
                        player_id: bpid,
                        level: diff,
                    });
                    q.add_payload_event(QueuedEvent::PlayerInfo {
                        player_id: bpid,
                        connection_id: first_conn_id,
                    });
                    q.add_payload_event(QueuedEvent::TeamInfo {
                        entity_id: bpid,
                        team: "Team2".to_string(),
                    });
                    if let Some((_, c)) = bot_color {
                        q.add_payload_event(QueuedEvent::ColorInfo {
                            entity_id: bpid,
                            r: c.color.r,
                            g: c.color.g,
                            b: c.color.b,
                        });
                    }
                    for &sid in &done.bot_soldier_ids {
                        q.add_payload_event(QueuedEvent::SoldierInfo {
                            soldier_id: sid,
                            player_id: bpid,
                        });
                        q.add_payload_event(QueuedEvent::TeamInfo {
                            entity_id: sid,
                            team: "Team2".to_string(),
                        });
                        q.add_payload_event(QueuedEvent::LifeInfo {
                            entity_id: sid,
                            alive: true,
                        });
                        q.add_payload_event(QueuedEvent::EntityEffectInfo {
                            entity_id: sid,
                            effect_type: "AshEffect".to_string(),
                        });
                    }
                }

                q.add_payload_event(QueuedEvent::ClearObstacles);
                for o in &final_obstacles {
                    q.add_payload_event(QueuedEvent::AddObstacle {
                        pos_x: o.x,
                        pos_y: o.y,
                        radius: o.r,
                    });
                }
                for &(eid, coords) in &placed {
                    q.add_payload_event(QueuedEvent::PosInfo {
                        entity_id: eid,
                        pos_x: coords[0],
                        pos_y: coords[1],
                        radius: coords[2],
                    });
                }
            }

            let _ = client_remote_host.execute_start_game();
            *last_level = Some(cmd.to_string());
            let _ = outbound.send(RxTxData::Text(format!("level_ready:{cmd}")));
        }
        return;
    }

    if let Some(new_name) = cmd.strip_prefix(SERVER_NAME_PREFIX) {
        *default_name = new_name.to_string();
        let _ = game_state_manager.borrow_mut().set_name(new_name);
        let _ = game_state_manager.borrow_mut().take_outbox();
        event_queue
            .borrow_mut()
            .add_payload_event(QueuedEvent::GameNameInfo {
                game_name: new_name.to_string(),
            });
        return;
    }

    if cmd == SERVER_RESET_MODES_CMD {
        {
            let mut mm = mode_manager.borrow_mut();
            let _ = mm.set_time_mode(TimeMode::Timer1m);
            let _ = mm.set_axis_mode(AxisMode::EveryUnit);
            let _ = mm.set_function_mode(FunctionMode::NormalFunction);
            let _ = mm.take_outbox();
        }
        {
            let mut tm = turn_manager.borrow_mut();
            tm.set_turn_mode(TurnMode::SequentialTurns);
            let _ = tm.take_outbox();
        }
        {
            let mut th = tick_handler.borrow_mut();
            th.current_tick = 0;
            th.elapsed_nanos = 0;
        }
        {
            let bits = client_remote_host.gsm_bits_mut();
            bits.reset_targets_on_partial_hit = false;
            bits.return_to_setup_tick = None;
            bits.pending_fire.clear();
            bits.pending_tick_triggers.clear();
            bits.shot_results.clear();
            bits.sync_waiting.clear();
        }
        let mut gsm = game_state_manager.borrow_mut();
        gsm.room.time_mode = "Timer1m".to_string();
        gsm.room.axis_mode = "EveryUnit".to_string();
        gsm.room.function_mode = "NormalFunction".to_string();
        gsm.room.turn_mode = "SequentialTurns".to_string();
        let _ = gsm.set_turn_limit_opt(None);
        let _ = gsm.set_state(client_remote_host.gsm_bits_mut(), GameState::Setup, &[]);
        let _ = gsm.set_name(default_name);
        let _ = gsm.set_lock(client_remote_host.gsm_bits_mut(), false);
        let _ = gsm.take_outbox();
        drop(gsm);

        let mut q = event_queue.borrow_mut();
        q.add_payload_event(QueuedEvent::TimeModeInfo {
            time_mode: "Timer1m".to_string(),
        });
        q.add_payload_event(QueuedEvent::AxisModeInfo {
            axis_mode: "EveryUnit".to_string(),
        });
        q.add_payload_event(QueuedEvent::FunctionModeInfo {
            function_mode: "NormalFunction".to_string(),
        });
        q.add_payload_event(QueuedEvent::TurnModeInfo {
            turn_mode: "SequentialTurns".to_string(),
        });
        q.add_payload_event(QueuedEvent::GameStateInfo {
            game_state: GameState::Setup.as_str().to_string(),
        });
        q.add_payload_event(QueuedEvent::GameNameInfo {
            game_name: default_name.clone(),
        });
        q.add_payload_event(QueuedEvent::LockInfo { lock: false });
    }
}

/// 托管内嵌 `game_server_thread` 的高层句柄（供 Wave 4 Slice 3 战役/LAN 房主路径使用）。
pub struct EmbeddedServerHandle {
    pub server: GraphwarGameServer,
    port_rx: Option<mpsc::Receiver<Result<u16, String>>>,
    cached_port: Option<u16>,
    bound_addr: Arc<Mutex<Option<std::net::SocketAddr>>>,
    pub room_info: Arc<Mutex<GameInfo>>,
    pub room_state: Arc<Mutex<RoomInfoState>>,
    pub summary: Arc<Mutex<Option<ServerThreadSummary>>>,
}

impl GraphwarGameServer {
    /// 以原版 `start` 线程模型拉起真实的 `game_server_thread`（含 20-manager 装配与 60 Hz 循环）。
    pub fn spawn_embedded(
        room_id: Option<u16>,
        config: ServerThreadConfig,
    ) -> EmbeddedServerHandle {
        let room_info = Arc::new(Mutex::new(GameInfo::default()));
        let room_state = Arc::new(Mutex::new(RoomInfoState::default()));
        let summary = Arc::new(Mutex::new(None));
        let bound_addr = Arc::new(Mutex::new(None));

        let ri = Arc::clone(&room_info);
        let rs = Arc::clone(&room_state);
        let sum = Arc::clone(&summary);
        let ba = Arc::clone(&bound_addr);

        let (server, port_rx) = Self::start(room_id, move |endpoints, port_tx| {
            let channels = ServerThreadChannels {
                inbound: endpoints.inbound,
                outbound: endpoints.outbound,
                port_tx,
                room_info: ri,
                room_state: rs,
            };
            let result = game_server_thread_inner(config, channels, Some(ba));
            if let Ok(mut slot) = sum.lock() {
                *slot = Some(result);
            }
        });

        EmbeddedServerHandle {
            server,
            port_rx: Some(port_rx),
            cached_port: None,
            bound_addr,
            room_info,
            room_state,
            summary,
        }
    }
}

impl EmbeddedServerHandle {
    /// 首次调用时阻塞读取 `game_server_thread` 上报的端口并缓存（与 `ServerPortSlot::get_server_port` 同口径）。
    pub fn get_server_port(&mut self) -> Result<u16, String> {
        if let Some(p) = self.cached_port {
            return Ok(p);
        }
        let Some(rx) = self.port_rx.take() else {
            return Err(SERVER_THREAD_DIED.to_string());
        };
        match rx.recv() {
            Ok(Ok(port)) => {
                self.cached_port = Some(port);
                Ok(port)
            }
            Ok(Err(e)) => Err(e),
            Err(_) => Err(SERVER_THREAD_DIED.to_string()),
        }
    }

    /// 返回实际监听地址（在 `get_server_port()` 成功后可用）。
    pub fn bound_addr(&self) -> Option<std::net::SocketAddr> {
        self.bound_addr.lock().ok().and_then(|g| *g)
    }

    /// 返回本机客户端应连向此内嵌服务端的环回地址（IPv6 双栈优先 `[::1]:port`，IPv4 回退 `127.0.0.1:port`）。
    pub fn local_connect_addr(&mut self) -> Result<std::net::SocketAddr, String> {
        let port = self.get_server_port()?;
        let is_v6 = self.bound_addr().is_some_and(|a| a.is_ipv6());
        let ip = if is_v6 {
            std::net::IpAddr::V6(std::net::Ipv6Addr::LOCALHOST)
        } else {
            std::net::IpAddr::V4(std::net::Ipv4Addr::LOCALHOST)
        };
        Ok(std::net::SocketAddr::new(ip, port))
    }

    /// 向服务端线程下发战役关卡命令（如 `"level_6"`）。
    pub fn setup_level(&self, level_name: &str) -> bool {
        self.server
            .to_server
            .send(RxTxData::Text(level_name.to_string()))
            .is_ok()
    }

    /// 向服务端线程下发改名命令（自动加 `"name_"` 前缀）。
    pub fn set_room_name(&self, name: &str) -> bool {
        self.server
            .to_server
            .send(RxTxData::Text(format!("{SERVER_NAME_PREFIX}{name}")))
            .is_ok()
    }

    /// 向服务端线程下发 `"reset_modes"` 命令。
    pub fn reset_modes(&self) -> bool {
        self.server
            .to_server
            .send(RxTxData::Text(SERVER_RESET_MODES_CMD.to_string()))
            .is_ok()
    }

    /// 读取当前共享的 `GameInfo` 快照。
    pub fn room_info_snapshot(&self) -> GameInfo {
        self.room_info
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default()
    }

    /// 发送 `"stop"` 命令并 join 后台服务端线程（失败按 `SERVER_JOIN_FAILED_MSG` 报错），返回退出摘要。
    pub fn stop(&mut self) -> Option<ServerThreadSummary> {
        let _ = self
            .server
            .to_server
            .send(RxTxData::Text(SERVER_STOP_CMD.to_string()));
        self.server.join().expect(SERVER_JOIN_FAILED_MSG);
        self.summary.lock().ok().and_then(|s| s.clone())
    }
}

#[cfg(test)]
mod f3_start_tests {
    use super::*;

    /// 线程名与 `.rodata` 字面量：`Some(id)` ⇒ `room-{id}`；`None` ⇒ `room-auto`。
    #[test]
    fn thread_name_matches_the_rodata_literals() {
        assert_eq!(GraphwarGameServer::thread_name(None), "room-auto");
        assert_eq!(GraphwarGameServer::thread_name(Some(7)), "room-7");
        assert_eq!(GraphwarGameServer::thread_name(Some(0)), "room-0");
        // 长度自校验：9 / 34（见两个常量的文档）。
        assert_eq!(AUTO_THREAD_NAME.len(), 9);
        assert_eq!(THREAD_NAME_PREFIX, "room-");
        assert_eq!(SPAWN_FAILED_MSG.len(), 34);
    }

    /// `start` 真的拉起命名线程，三条通道全部接通：端口结果、双向收发、正常 join。
    #[test]
    fn start_spawns_a_named_thread_and_wires_three_channels() {
        let (mut server, port_rx) = GraphwarGameServer::start(Some(7), |endpoints, port_tx| {
            assert_eq!(std::thread::current().name(), Some("room-7"));
            // 外部 → 服务端线程
            let inbound = endpoints.inbound.recv().expect("外部 → 服务端消息");
            assert_eq!(inbound, RxTxData::Text("ping".into()));
            // 服务端线程 → 外部
            endpoints
                .outbound
                .send(RxTxData::Text("pong".into()))
                .expect("服务端 → 外部消息");
            // 端口结果
            port_tx.send(Ok(40404)).expect("端口上报");
        });

        assert_eq!(server.thread_name, "room-7");
        server
            .to_server
            .send(RxTxData::Text("ping".into()))
            .expect("外部发送");
        assert_eq!(port_rx.recv().expect("端口结果"), Ok(40404));
        assert_eq!(
            server.from_server.recv().expect("服务端应答"),
            RxTxData::Text("pong".into())
        );
        assert!(server.is_running());
        server.join().expect("服务端线程正常退出");
        assert!(!server.is_running());
        // 幂等。
        server.join().expect("重复 join 不 panic");
    }

    /// `room_id = None` ⇒ 线程名就是 `room-auto`，字节帧也能原样过通道。
    #[test]
    fn start_with_none_names_the_thread_room_auto() {
        let (mut server, port_rx) = GraphwarGameServer::start(None, |endpoints, port_tx| {
            assert_eq!(std::thread::current().name(), Some(AUTO_THREAD_NAME));
            endpoints
                .outbound
                .send(RxTxData::Bytes(vec![1, 2, 3]))
                .expect("字节帧");
            port_tx.send(Ok(0)).expect("端口上报");
        });

        assert_eq!(
            server.from_server.recv().expect("字节帧"),
            RxTxData::Bytes(vec![1, 2, 3])
        );
        assert_eq!(port_rx.recv().expect("端口结果"), Ok(0));
        server.join().expect("join");
    }

    /// 启动错误也走同一条结果通道（`Err(String)` 原样到达外部）。
    #[test]
    fn start_forwards_the_bind_error_over_the_port_channel() {
        let (mut server, port_rx) = GraphwarGameServer::start(Some(9), |_endpoints, port_tx| {
            port_tx
                .send(Err("Server failed to bind: address in use".into()))
                .expect("错误上报");
        });
        assert_eq!(
            port_rx.recv().expect("结果"),
            Err("Server failed to bind: address in use".into())
        );
        server.join().expect("join");
    }
}

#[cfg(test)]
mod f3_room_info_update_tests {
    use super::*;
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use crate::graphwar_turn_manager::TurnMode;

    /// 一个装好 4 个真实管理器 + [`RoomInfoState`] 的夹具。
    ///
    /// 第 5 个管理器（`GraphwarServerConnectionHandler`）的 `+0x94` 端口在当前
    /// 模型里没有字段，由 [`RoomInfoState::local_port`] 承接（见该类型文档）。
    struct Fixture {
        data: GameServerData,
        update: RoomInfoUpdate,
        game_state_manager: Rc<RefCell<GraphwarGameStateManager>>,
        player_manager: Rc<RefCell<GraphwarPlayerManager>>,
        mode_manager: Rc<RefCell<GraphwarModeManager>>,
        turn_manager: Rc<RefCell<TurnManager>>,
        state: Arc<Mutex<RoomInfoState>>,
        room_info: Arc<Mutex<GameInfo>>,
    }

    fn fixture() -> Fixture {
        let game_state_manager = Rc::new(RefCell::new(GraphwarGameStateManager::new(
            RoomState {
                room_name: "Alpha".into(),
                game_state: "WaitingForFunctions".into(),
                axis_mode: "NoAxis".into(),
                function_mode: "NormalFunction".into(),
                turn_mode: "SequentialTurns".into(),
                time_mode: "Timer1m".into(),
            },
            Vec::new(),
            Vec::new(),
            (0, 0),
        )));
        let player_manager = Rc::new(RefCell::new(GraphwarPlayerManager::new()));
        player_manager.borrow_mut().add_player(1, 10);
        player_manager.borrow_mut().add_player(2, 20);
        let mode_manager = Rc::new(RefCell::new(GraphwarModeManager::new(
            AxisMode::OnlyMain,
            FunctionMode::DiffEqFunction,
            TimeMode::Timer2m,
        )));
        let turn_manager = Rc::new(RefCell::new(TurnManager::new()));
        turn_manager
            .borrow_mut()
            .set_turn_mode(TurnMode::SimultaneousTurns);

        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        {
            let mut container = modules.borrow_mut();
            container.add_module(Rc::clone(&game_state_manager));
            container.add_module(Rc::clone(&player_manager));
            container.add_module(Rc::clone(&mode_manager));
            container.add_module(Rc::clone(&turn_manager));
        }

        let state = Arc::new(Mutex::new(RoomInfoState {
            manager_bytes: ManagerBytes {
                lock: true,
                ..ManagerBytes::default()
            },
            local_port: 35245,
            dirty: false,
        }));
        let room_info = Arc::new(Mutex::new(GameInfo::default()));
        let mut data = GameServerData::new(
            Rc::clone(&modules),
            Arc::clone(&state),
            Arc::clone(&room_info),
        );
        let update = data.subscribe_to_room_info_updates();

        Fixture {
            data,
            update,
            game_state_manager,
            player_manager,
            mode_manager,
            turn_manager,
            state,
            room_info,
        }
    }

    /// 闭包体把 `GameInfo` 的 **9 个字段**逐项写成管理器快照：
    /// `::1` 地址、房名、锁位、玩家数、`game_state`、四项模式。
    #[test]
    fn closure_syncs_all_nine_game_info_fields_from_manager_snapshots() {
        let f = fixture();
        f.update.call();

        let info = f.room_info.lock().expect("GameInfo");
        assert_eq!(info.room_name, "Alpha");
        assert_eq!(info.game_state, GameState::WaitingForFunctions);
        assert_eq!(info.current_player_count, 2);
        assert_eq!(info.address, "[::1]:35245");
        assert_eq!(info.axis_mode, AxisMode::OnlyMain);
        assert_eq!(info.function_mode, FunctionMode::DiffEqFunction);
        assert_eq!(info.turn_mode, TurnMode::SimultaneousTurns);
        assert_eq!(info.time_mode, TimeMode::Timer2m);
        assert!(info.locked);
        drop(info);

        // 捕获 `+0x08` 的"有更新"字节：每次整播都置 1。
        let state = f.state.lock().expect("RoomInfoState");
        assert!(state.dirty);
        assert_eq!(state.local_port, 35245);
        assert!(
            state.manager_bytes.lock,
            "锁位只从 GameStateManager 的同一格（ManagerBytes.lock）读"
        );
    }

    /// 管理器状态改了之后再触发一次，`GameInfo` **整份覆盖**（不是只改变化的字段）。
    #[test]
    fn second_trigger_overwrites_the_whole_game_info() {
        let f = fixture();
        f.update.call();
        assert_eq!(f.room_info.lock().unwrap().room_name, "Alpha");

        // ① 改 4 个管理器。
        {
            let mut gsm = f.game_state_manager.borrow_mut();
            gsm.room.room_name = "Beta".into();
            gsm.room.game_state = "ExecutingResults".into();
        }
        f.player_manager.borrow_mut().add_player(3, 30);
        f.player_manager.borrow_mut().add_player(4, 40);
        f.player_manager.borrow_mut().add_player(5, 50);
        {
            let mut modes = f.mode_manager.borrow_mut();
            modes.axis_mode = AxisMode::EveryFive;
            modes.function_mode = FunctionMode::NormalFunction;
            modes.time_mode = TimeMode::TimerInf;
        }
        f.turn_manager
            .borrow_mut()
            .set_turn_mode(TurnMode::SequentialTurns);

        // ② 改捕获 `+0x08` 的状态（锁位 + 端口），并把 dirty 先清掉。
        {
            let mut state = f.state.lock().expect("RoomInfoState");
            state.manager_bytes.lock = false;
            state.local_port = 40000;
            state.dirty = false;
        }

        // ③ 第二次触发。
        f.update.call();

        let info = f.room_info.lock().expect("GameInfo");
        assert_eq!(info.room_name, "Beta");
        assert_eq!(info.game_state, GameState::ExecutingResults);
        assert_eq!(info.current_player_count, 5);
        assert_eq!(info.address, "[::1]:40000");
        assert_eq!(info.axis_mode, AxisMode::EveryFive);
        assert_eq!(info.function_mode, FunctionMode::NormalFunction);
        assert_eq!(info.turn_mode, TurnMode::SequentialTurns);
        assert_eq!(info.time_mode, TimeMode::TimerInf);
        assert!(!info.locked);
        drop(info);

        assert!(f.state.lock().expect("RoomInfoState").dirty);
    }

    /// 9 条事件名逐条登记（与 arm64 `0x484624..0x484a3c` / x86 `0x451560..0x451913` 同序）。
    #[test]
    fn subscription_registers_the_nine_observed_events_in_order() {
        let f = fixture();
        assert_eq!(f.update.event_names(), &ROOM_INFO_UPDATE_EVENTS[..]);
        assert_eq!(ROOM_INFO_UPDATE_EVENTS.len(), 9);
        for name in ROOM_INFO_UPDATE_EVENTS {
            assert_eq!(
                f.data.room_info_subscriber_count(name),
                1,
                "{name} 应恰好注册一次"
            );
        }
        // 事件名长度 = 反汇编里 `mov w2,#imm` / `mov edx,imm` 的立即数。
        let expected = [20usize, 17, 21, 20, 24, 20, 20, 20, 15];
        for (name, len) in ROOM_INFO_UPDATE_EVENTS.iter().zip(expected) {
            assert_eq!(name.len(), len, "{name}");
        }
        assert_eq!(ROOM_INFO_LOCAL_ADDR, "::1");
        assert_eq!(ROOM_INFO_UPDATE_CLOSURE_X86_SIZE, 0x8f9);
        assert_eq!(ROOM_INFO_UPDATE_CLOSURE_ARM64_SIZE, 0x8d4);
    }
}
