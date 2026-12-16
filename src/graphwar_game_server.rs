//! 本机游戏服务端与测试用的单连接对局驱动。
//!
//! 〔观测〕客户端通过 [`GraphwarGameServer`] 启动 [`game_server_thread`]，
//! 取得实际绑定端口，再让本机玩家连接。工作线程装配 [`GameServerData`]，
//! 按帧推进连接、事件和控制命令。房间信息由 [`RoomInfoUpdate`] 在订阅回调内发布。
//! Linux `0x44f1f0`、`0x451f5b`、`0x452379` 与 Windows `0x170ae0` 等入口见
//! `docs/06-verification.md` §51、§130。
//!
//! [`run`]、[`serve_stream`] 和 [`serve_stream_logged`] 供测试和命令行调用。
//! 这一支用 [`Config`] 指定出场顺序，允许服务端为电脑玩家选函数并快速推进结算。
//! 这些便于复现实验的策略只适用于该驱动。原版房间的同步、轮转和电脑玩家行为
//! 分别追踪连接处理器、回合管理器和客户端的函数进化路径。

use crate::graphwar_function_evolutionator::VarMode;
use crate::game::{AiConfig, GraphwarGameStateManager, Match, PopScope, TurnStart};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_level_generator;
use crate::graphwar_mode_manager::GraphwarModeManager;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::_scaffold::protocol::{parse_message, Frame, RawMessage};
use crate::_scaffold::rng::ChaCha12;
use crate::server::{on_new_connection, on_tick_request, RoomState};
use crate::graphwar_server_connection_handler::{GraphwarServerConnectionHandler, ServerListener};

use crate::graphwar_shot_calculator::settle::Target;
use crate::graphwar_turn_manager::{SkipReason, Team, TurnManager};
use crate::graphwar_game_state_manager::GraphwarGameState as GameState;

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
/// 离线 serve_match 的 Config::default 从系统取得种子。实机房间另见 ServerThreadConfig。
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
                    eprintln!("ENDED at turn {}", mref.turn_count);
                    break;
                }
                // 下一位：走轮转（`docs/117` §2）。
                let adv = advance(mref, &order, &mut at, &mut log, now_ms(), &cfg.time_mode);
                send(sock, &adv.messages)?;
                current = adv.current;
                if current.is_none() {
                    // 一个能开火的玩家都没有 ⇒ 无人可继续。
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
// 7. 端口交接与线程生命周期。Linux 0x44f1f0..0x4500c0，详见 docs/06 §51。
//
// 原版用一条端口结果通道 + 一份 Option<u16> 缓存，取走接收端时写入 3。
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

/// 未请求端口（自动分配端口）时，服务端线程的名字。
///
/// 档位：**观测**（arm64 `.rodata 0x1a013f` = `"room-auto"`，长度 9）。
pub const AUTO_THREAD_NAME: &str = "room-auto";

/// 已请求端口时，服务端线程名的前缀。
///
/// 档位：**观测**（arm64 `.rodata 0x18f34e` = `"room-"`；完整名 = 前缀 + 十进制端口）。
pub const THREAD_NAME_PREFIX: &str = "room-";

/// `Builder::spawn` 失败时 `.expect(...)` 的 panic 文案（34 字节）。
///
/// 档位：**观测**（arm64 `.rodata 0x1a0148` / x86 `0x1c0ebf`，长度立即数 34）。
pub const SPAWN_FAILED_MSG: &str = "Failed to spawn game server thread";

/// 〔观测〕Android 0x433870 的 Channel<RxTxData> 与 Channel<String>
/// 共用析构。0x483534、0x483564 分别清理两条通道，0x482a20 和 0x482f04
/// 发送的命令占 24 B（容量、指针、字节长），后接 8 B 队列状态。
/// 〔推断〕两个方向暂用同一透明包装。符号合并使各方向的具体泛型实参、
/// 原始字段名仍不可辨。未观测到反向帧，不假设有独立的二进制变体。
#[derive(Debug, PartialEq, Eq)]
#[repr(transparent)]
pub struct RxTxData(pub String);

impl From<&str> for RxTxData {
    fn from(command: &str) -> Self {
        Self(command.to_owned())
    }
}

/// 〔观测〕Linux 0x44f560..0x44f6d1 / Android 0x482cc4。Backend +0x60 的
/// 128 B 本体。线程、端口结果和房间信息只在这里持有，三个 Option 通道
/// 在构造时均为空。Windows 0x170b3d..0x170b61 更新 +0x30 的房名，
/// Linux 0x521754..0x521766 按字节释放。字段名和反向通道元素类型仍属推断。
#[repr(C)]
pub struct GraphwarGameServer {
    pub to_server: Option<mpsc::Sender<RxTxData>>,
    pub from_server: Option<mpsc::Receiver<RxTxData>>,
    pub port_rx: Option<mpsc::Receiver<Result<u16, String>>>,
    /// 最近一次 set_name 的输入。房间线程处理命令后才可能更新 room_info。
    pub name: String,
    pub room_info: Arc<Mutex<GameInfo>>,
    pub room_state: Arc<Mutex<bool>>,
    pub thread: Option<std::thread::JoinHandle<()>>,
    pub requested_port: Option<u16>,
    pub cached_port: Option<u16>,
    pub check_single_connection: bool,
}

impl GraphwarGameServer {
    pub fn new(requested_port: Option<u16>, check_single_connection: bool) -> Self {
        use crate::graphwar_mode_manager::{AxisMode, TimeMode};
        // 0x44f5e2..0x44f62e。由 0x5060d0 / 0x46b210 将原版初值序列化核实。
        let info = GameInfo {
            game_state: GameState::Disconnected,
            address: (std::net::Ipv6Addr::UNSPECIFIED, 0).into(),
            axis_mode: AxisMode::EveryUnit,
            time_mode: TimeMode::Timer1m,
            ..GameInfo::default()
        };
        Self {
            to_server: None,
            from_server: None,
            port_rx: None,
            name: String::new(),
            room_info: Arc::new(Mutex::new(info)),
            room_state: Arc::new(Mutex::new(false)),
            thread: None,
            requested_port,
            cached_port: None,
            check_single_connection,
        }
    }

    pub fn thread_name(port: Option<u16>) -> String {
        match port {
            Some(n) => format!("{THREAD_NAME_PREFIX}{n}"),
            None => AUTO_THREAD_NAME.to_owned(),
        }
    }

    /// 0x44f990 / 0x483090。名称取请求端口，允许 None 与 Some(0) 走不同路径。
    pub fn start(&mut self, config: ServerThreadConfig) {
        self.start_on(move |channels| {
            game_server_thread(config, channels);
        });
    }

    /// 允许对拍时仅替换线程体。三对通道、两个 Arc 和线程名均走同一条路径。
    #[doc(hidden)]
    #[inline(always)]
    pub fn start_on(&mut self, run: impl FnOnce(ServerThreadChannels) + Send + 'static) {
        let (to_server, inbound) = mpsc::channel();
        let (outbound, from_server) = mpsc::channel();
        let (port_tx, port_rx) = mpsc::channel();
        let channels = ServerThreadChannels {
            port_tx,
            inbound,
            outbound,
            room_info: self.room_info.clone(),
            room_state: self.room_state.clone(),
            requested_port: self.requested_port,
            check_single_connection: self.check_single_connection,
        };
        let handle = std::thread::Builder::new()
            .name(Self::thread_name(self.requested_port))
            .spawn(move || run(channels))
            .expect(SPAWN_FAILED_MSG);
        self.to_server = Some(to_server);
        self.from_server = Some(from_server);
        self.port_rx = Some(port_rx);
        self.thread = Some(handle);
    }

    /// Windows 0x170ae0。先保留整个字符串，即使发送端为空或接收端已经关闭。
    pub fn set_name(&mut self, name: &str) {
        self.name = name.to_owned();
        if let Some(tx) = &self.to_server {
            let _ = tx.send(RxTxData(format!("{SERVER_NAME_PREFIX}{name}")));
        }
    }

    /// Windows 0x16f690。模式和默认名称由工作线程收到命令后重置。
    pub fn reset_modes(&self) {
        if let Some(tx) = &self.to_server {
            let _ = tx.send(SERVER_RESET_MODES_CMD.into());
        }
    }

    /// Windows 0x16fd90。只读更新标志。
    pub fn is_game_info_updated(&self) -> bool {
        *self.room_state.lock().expect("room update mutex poisoned")
    }

    /// Windows 0x16f7f0。0x16f846 第三个 ABI 实参为零时消费更新。
    /// 读取期间持有两把锁，复制后依次释放标志和房间信息。
    pub fn get_game_info(&self, keep_updated: bool) -> GameInfo {
        let mut updated = self.room_state.lock().expect("room update mutex poisoned");
        if !keep_updated {
            *updated = false;
        }
        let info = self.room_info.lock().expect("GameInfo mutex poisoned");
        let result = info.clone();
        drop(updated); // 0x16f8f6
        drop(info); // 0x16f918
        result
    }

    /// 0x44f1f0 / 0x48297c / PE 0x16f730。原样传递关卡键，保留空串和前缀。
    /// 返回值只给复原宿主报告发送状态，未见原版使用发送结果。
    pub fn setup_level(&self, name: &str) -> bool {
        self.to_server.as_ref().is_some_and(|tx| tx.send(name.into()).is_ok())
    }

    /// 0x44f2b0 / 0x482a5c。先检查缓存，再取走接收端。包含错误和断线在内
    /// 只阻塞接收一次。成功缓存 Some(0) 也必须命中，不能用端口零代替 None。
    pub fn get_server_port(&mut self) -> Option<u16> {
        if self.cached_port.is_none() {
            let rx = self.port_rx.take()?;
            match rx.recv() {
                Ok(Ok(port)) => self.cached_port = Some(port),
                Ok(Err(err)) => eprintln!("{LOG_FMT_FILE_LINE} - {SERVER_BIND_FAILED_PREFIX}{err}"),
                Err(_) => eprintln!("{LOG_FMT_FILE_LINE} - {SERVER_THREAD_DIED}"),
            }
        }
        self.cached_port
    }

    /// 0x44f750 / 0x482e74。先 take 句柄。无 sender 时直接释放句柄，
    /// 有 sender 时即使发送失败也 join。工作线程异常只记录日志。
    pub fn stop(&mut self) {
        let Some(thread) = self.thread.take() else { return };
        if let Some(tx) = &self.to_server {
            let _ = tx.send(SERVER_STOP_CMD.into());
            if thread.join().is_err() {
                eprintln!("{SERVER_JOIN_FAILED_MSG}");
            }
        }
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
/// `GraphwarServerConnectionHandler`（对象 `+0x94` 的本地端口，会写进 `GameInfo.address`）。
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

/// 〔观测〕Linux 0x451981..0x451a1a 的 120 B 局部对象。三个房间信息捕获物
/// 在本体内依次为容器、共享 GameInfo 和更新标志。0x4514bb 组装闭包时交换后两项。
#[repr(C)]
pub struct GameServerData {
    pub default_name: String,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub event_handler: GraphwarEventHandler,
    pub modules: Rc<RefCell<GraphwarModuleContainer>>,
    pub room_info: Arc<Mutex<GameInfo>>,
    pub state: Arc<Mutex<bool>>,
    pub running: bool,
}

impl GameServerData {
    fn module<M: 'static>(&self) -> Rc<RefCell<M>> {
        self.modules.borrow().get_module().expect("server module")
    }

    /// 用三个句柄建一个 `GameServerData`。
    ///
    /// **构造函数本身没有独立符号**（原版 `new` 内联在 `game_server_thread` 里）；
    /// 这里只构造队列与局部字段。随后 [`Self::assemble`] 填充容器并登记回调。
    pub fn new(
        modules: Rc<RefCell<GraphwarModuleContainer>>,
        state: Arc<Mutex<bool>>,
        room_info: Arc<Mutex<GameInfo>>,
    ) -> Self {
        Self::with_queue(modules, state, room_info, Rc::new(RefCell::new(GraphwarEventQueue::new())))
    }

    fn with_queue(
        modules: Rc<RefCell<GraphwarModuleContainer>>,
        state: Arc<Mutex<bool>>,
        room_info: Arc<Mutex<GameInfo>>,
        queue: Rc<RefCell<GraphwarEventQueue>>,
    ) -> Self {
        Self {
            default_name: String::new(),
            event_queue: Rc::clone(&queue),
            event_handler: GraphwarEventHandler::new(queue),
            modules,
            room_info,
            state,
            running: true,
        }
    }

    /// Linux 0x4500c0..0x451a72。按构造顺序逐项注册，最后登记九个房间信息回调。
    pub fn assemble<L: ServerListener>(
        &mut self,
        listener: L,
        check_single_connection: bool,
    ) -> RoomInfoUpdate {
        use crate::graphwar_ban_list::GraphwarBanList;
        use crate::graphwar_color_manager::GraphwarColorManager;
        use crate::graphwar_effect_manager::GraphwarEffectManager;
        use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
        use crate::graphwar_function_manager::GraphwarFunctionManager;
        use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
        use crate::graphwar_life_manager::LifeState;
        use crate::graphwar_name_manager::GraphwarNameManager;
        use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
        use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
        use crate::graphwar_rank_manager::GraphwarRankManager;
        use crate::graphwar_soldier_manager::SoldierTable;
        use crate::graphwar_target_manager::GraphwarTargetManager;
        use crate::graphwar_team_manager::GraphwarTeamManager;
        use crate::graphwar_tick_handler::GraphwarTickHandler;

        let modules = &self.modules;
        let weak_modules = Rc::downgrade(modules);
        let event_queue = &self.event_queue;
        let tick_handler = GraphwarTickHandler::new(&mut self.event_handler, Rc::clone(event_queue));
        modules.borrow_mut().add_module(tick_handler);
        let ban_list = GraphwarBanList::new();
        modules.borrow_mut().add_module(ban_list);
        let server_conn_handler = GraphwarServerConnectionHandler::new(
            &mut self.event_handler, event_queue.clone(), weak_modules.clone(), listener,
            check_single_connection,
        );
        modules.borrow_mut().add_module(server_conn_handler);
        let player_manager = GraphwarPlayerManager::new(&mut self.event_handler, event_queue.clone(), weak_modules.clone());
        modules.borrow_mut().add_module(player_manager);
        let soldier_manager = SoldierTable::new(&mut self.event_handler, event_queue.clone(), weak_modules.clone());
        modules.borrow_mut().add_module(soldier_manager);
        let plane_pos_manager = GraphwarPlanePosManager::new(
            &mut self.event_handler, Rc::clone(event_queue),
        );
        modules.borrow_mut().add_module(plane_pos_manager);
        let game_state_manager = GraphwarGameStateManager::new(
            &mut self.event_handler,
            event_queue.clone(),
            weak_modules.clone(),
            true,
        );
        modules.borrow_mut().add_module(game_state_manager);
        let function_manager =
            GraphwarFunctionManager::new(Rc::clone(event_queue), weak_modules.clone());
        modules.borrow_mut().add_module(function_manager);
        let target_manager = GraphwarTargetManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(target_manager);
        let team_manager = GraphwarTeamManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(team_manager);
        let life_manager = LifeState::new(&mut self.event_handler, Rc::clone(event_queue));
        modules.borrow_mut().add_module(life_manager);

        let obstacle_manager = GraphwarObstacleManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(obstacle_manager);
        let turn_manager = TurnManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(turn_manager);
        let effect_manager = GraphwarEffectManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(effect_manager);
        let mode_manager = GraphwarModeManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(mode_manager);
        let graphics_manager = GraphwarGraphicsManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(graphics_manager);
        let entity_effect_manager = GraphwarEntityEffectManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(entity_effect_manager);
        let name_manager = GraphwarNameManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(name_manager);
        let color_manager = GraphwarColorManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(color_manager);
        let rank_manager = GraphwarRankManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(rank_manager);


        self.subscribe_room_info_for::<L>()
    }

    /// 0x45157b..0x451913。每项各持三个句柄，按实际派发时刻重读所有字段。
    pub fn subscribe_to_room_info_updates(&mut self) -> RoomInfoUpdate {
        self.subscribe_room_info_for::<TcpListener>()
    }

    fn subscribe_room_info_for<L: ServerListener>(&mut self) -> RoomInfoUpdate {
        let update = RoomInfoUpdate {
            modules: Rc::clone(&self.modules),
            state: Arc::clone(&self.state),
            room_info: Arc::clone(&self.room_info),
        };
        for name in ROOM_INFO_UPDATE_EVENTS {
            let callback = update.clone();
            self.event_handler.subscribe_to_event(name, Box::new(move |_| callback.call_for::<L>()));
        }
        update
    }

    /// 某个房间信息事件上挂了几个订阅者（验收用；原版没有这个 getter）。
    pub fn room_info_subscriber_count(&self, name: &str) -> usize {
        self.event_handler.subscriber_count(name)
    }
}

/// 闭包 `GameServerData::subscribe_to_room_info_updates::{{closure}}` 的替身。
///
/// 闭包 `+0x00` / `+0x08` / `+0x10` 分别来自 [`GameServerData`] 的 `+0x58` / `+0x68` / `+0x60`。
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
    state: Arc<Mutex<bool>>,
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
    /// 直接读取数据区 `+0x120` 的 `GameState` 判别值。
    ///
    pub fn call(&self) {
        self.call_for::<TcpListener>();
    }

    fn call_for<L: ServerListener>(&self) {
        let (room_name, game_state, current_player_count, local_port, axis_mode, function_mode, time_mode, turn_mode, locked) = {
            let modules = self.modules.borrow();
            let game_state_manager = modules
                .get_module::<GraphwarGameStateManager>()
                .expect("GameServerData: GraphwarGameStateManager 未注册");
            let game_state_manager = game_state_manager.borrow();
            let player_manager = modules
                .get_module::<GraphwarPlayerManager>()
                .expect("GameServerData: GraphwarPlayerManager 未注册");
            let player_manager = player_manager.borrow();
            let connection = modules
                .get_module::<GraphwarServerConnectionHandler<L>>()
                .expect("GameServerData: GraphwarServerConnectionHandler 未注册");
            let local_port = connection.borrow().local_port;
            let mode_manager = modules
                .get_module::<GraphwarModeManager>()
                .expect("GameServerData: GraphwarModeManager 未注册");
            let mode_manager = mode_manager.borrow();
            let turn_manager = modules
                .get_module::<TurnManager>()
                .expect("GameServerData: GraphwarTurnManager 未注册");
            let turn_manager = turn_manager.borrow();
            (
                game_state_manager.game_name.clone(),
                game_state_manager.state,
                u32::try_from(player_manager.len()).unwrap_or(u32::MAX),
                local_port,
                mode_manager.axis_mode,
                mode_manager.function_mode,
                mode_manager.time_mode,
                turn_manager.get_turn_mode(),
                game_state_manager.lock,
            )
        };

        // Linux 0x44eb52..0x44ed0d。与 get_game_info 以相同顺序加锁。
        // 写完房间快照再释放标志，防止读者消费更新却拿到旧房间。
        let mut updated = self.state.lock().expect("room update mutex poisoned");
        *updated = true;

        // `IpAddr::from_str("::1")` + 端口 ⇒ `[::1]:<port>`。
        let ip = IpAddr::from_str(ROOM_INFO_LOCAL_ADDR).expect("\"::1\" 是合法 IpAddr");
        let address = SocketAddr::new(ip, local_port);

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
        drop(info); // 0x44ece9
        drop(updated); // 0x44ed0d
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
    /// 第 7 槽的初始房间名。`reset_modes` 恢复最近的 `name_` 值，未设置时为空。
    pub room_name: String,
    /// None 使用服务线程的 ThreadRng。Some 为测试指定固定流，允许全零种子。
    pub seed: Option<[u8; 32]>,
    /// 若为 `true`，测试时钟交替给出到期与空闲两次读数，跳过实际休眠。
    /// 若为 `false`，按原版 60 Hz 实时单调时钟驱动。
    pub virtual_clock: bool,
    /// 可选 tick 上限：达到该 tick 计数后自动结束循环（`None` 表示一直运行直至收到 `"stop"`）。
    pub max_ticks: Option<u32>,
    /// 仅用于限制探针的休眠时间。原版按第二次读钟的余量完整休眠，默认 0 表示不限制。
    pub max_sleep_ms: u64,
}

impl Default for ServerThreadConfig {
    fn default() -> Self {
        Self {
            bind_addr: SERVER_DEFAULT_BIND_ADDR.to_string(),
            room_name: "Graphwar Game".to_string(),
            seed: None,
            virtual_clock: false,
            max_ticks: None,
            max_sleep_ms: 0,
        }
    }
}

/// 〔观测〕0x44f990 中传给 0x438830 的 72 B 捕获区。三个指针对分别
/// 对应服务端对象 +0x20、+0x00、+0x10 的另一端。反向通道的实际载荷未知。
#[repr(C)]
pub struct ServerThreadChannels {
    pub port_tx: mpsc::Sender<Result<u16, String>>,
    pub inbound: mpsc::Receiver<RxTxData>,
    pub outbound: mpsc::Sender<RxTxData>,
    pub room_info: Arc<Mutex<GameInfo>>,
    pub room_state: Arc<Mutex<bool>>,
    pub requested_port: Option<u16>,
    pub check_single_connection: bool,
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

/// 原版 `graphwar_game_server::game_server_thread`（独立自由函数，三平台反汇编恢复）。
///
/// 〔观测〕Linux 0x4500c0。端口上报后启动时钟循环，订阅者在 Tick 出队时读写网络。
/// 未到期才读取控制命令并再次查时钟。停机时先写日志，再清理玩家和剩余事件。
/// 逐次时钟读数、两条事件泵路径和参考运行见 docs/06 §38。
pub fn game_server_thread(
    config: ServerThreadConfig,
    channels: ServerThreadChannels,
) -> ServerThreadSummary {
    game_server_thread_with(config, channels, |addr| TcpListener::bind(addr))
}

/// 对拍只替换 bind 边界。保留监听地址选择、端口回报、主循环和收尾。
#[inline(always)]
#[doc(hidden)]
pub fn game_server_thread_with<L: ServerListener>(
    config: ServerThreadConfig,
    channels: ServerThreadChannels,
    bind: impl FnOnce(&str) -> std::io::Result<L>,
) -> ServerThreadSummary {
    use crate::_scaffold::server_clock::ThreadClock;
    use std::time::Duration;

    // 0x450599..0x4506f6。错误原样走端口通道，日志前缀属于接收端。
    let bind_addr = match channels.requested_port {
        Some(port) => format!("[::]:{port}"),
        None => config.bind_addr.clone(),
    };
    let listener = match bind(&bind_addr) {
        Ok(l) => l,
        Err(e) => {
            let _ = channels.port_tx.send(Err(e.to_string()));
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
    let mut clock = ThreadClock {
        virtual_clock: config.virtual_clock,
        wait_for_commands: false,
        sleep_limit: (config.max_sleep_ms != 0).then(|| Duration::from_millis(config.max_sleep_ms)),
    };
    game_server_thread_on(config, channels, listener, &mut clock)
}

/// 端口与时钟可由测试替换。这里和 `handle_server_control_command` 在原版都属于
/// 0x4500c0 的同一函数体。已绑定 TCP 监听器和脚本流共用下面的循环。
#[doc(hidden)]
#[inline(always)]
pub fn game_server_thread_on<L: ServerListener>(
    config: ServerThreadConfig,
    channels: ServerThreadChannels,
    listener: L,
    clock: &mut impl crate::_scaffold::server_clock::ServerClock,
) -> ServerThreadSummary {
    use crate::graphwar_tick_handler::GraphwarTickHandler;

    let local_addr = listener
        .local_addr()
        .expect("bound listener must have local_addr");
    let local_port = local_addr.port();
    let mut data = GameServerData::new(
        Rc::new(RefCell::new(GraphwarModuleContainer::new())),
        channels.room_state.clone(),
        channels.room_info.clone(),
    );
    let rng = config.seed.as_ref().map_or(ChaCha12::Thread, ChaCha12::from_seed);
    let rng = Rc::new(RefCell::new(rng));
    let scope = crate::_scaffold::server_scope::ServerScope::new(&data.event_queue, rng);
    data.assemble(listener, channels.check_single_connection);
    let assembled_managers = data.modules.borrow().len();
    // 初始名字在第 7 槽。GameServerData +0 在收到 name_ 之前仍是空串。
    data.module::<GraphwarGameStateManager>()
        .borrow_mut()
        .game_name = config.room_name;
    // 0x451a99。Setup 已排队，此时尚未派发。
    let _ = channels.port_tx.send(Ok(local_port));

    let mut ticks_executed = 0u32;
    let mut periodic_checks = 0u32;
    let mut commands_handled = Vec::new();
    let mut last_level = None;
    while data.running {
        clock.before_poll(&mut data);
        let tick_handler = data.module::<GraphwarTickHandler>();
        // 0x451ba3..0x451bd3。两次独占借用之间释放时钟，错过多拍时回到循环顶部。
        let due = tick_handler.borrow_mut().should_tick();
        if due {
            tick_handler.borrow_mut().tick();
            ticks_executed = ticks_executed.wrapping_add(1);
            scope.during(|| data.event_handler.process_events());
            // 0x451be5..0x451c4c 在事件派发后重新读时钟。0x45250c 先读玩家数。
            let current = data.module::<GraphwarTickHandler>().borrow().current_tick();
            if current % SERVER_PERIODIC_TICK_MODULO == 0 {
                periodic_checks = periodic_checks.wrapping_add(1);
                let players = data.module::<GraphwarPlayerManager>();
                let count = u32::try_from(players.borrow().len()).unwrap();
                if count != 0 {
                    // 0x45258a、0x4525c6 只取得并检查借用，未触发房间信息回调。
                    let connections = data.module::<GraphwarServerConnectionHandler<L>>();
                    drop(connections.borrow());
                    let state = data.module::<GraphwarGameStateManager>();
                    drop(state.borrow());
                }
            }
        } else {
            // 0x451c95..0x45246a。stop 仅清 running，仍读到通道暂空。
            loop {
                let cmd = match channels.inbound.try_recv() {
                    Ok(RxTxData(cmd)) => cmd,
                    Err(mpsc::TryRecvError::Empty) => break,
                    Err(mpsc::TryRecvError::Disconnected) => {
                        // 宿主回收保护。替换对象时句柄被释放，避免留下无人可停的监听器。
                        // 0x3faf60 将断开和暂空合并，原版此时的后续清理时机未知。
                        data.running = false;
                        break;
                    }
                };
                scope.during(|| handle_server_control_command::<L>(&mut data, &cmd, &mut last_level));
                commands_handled.push(cmd);
            }
            // 0x4524da..0x4524f0。此处不处理队列。恰好到点仍调用 sleep(0)。
            let mut tick = tick_handler.borrow_mut();
            clock.before_wait(&mut tick);
            if let Some(remaining) = tick.get_time_to_tick() {
                clock.sleep(remaining);
            }
        }
        clock.after_poll(&data, &commands_handled, ticks_executed, periodic_checks);
        if config
            .max_ticks
            .is_some_and(|limit| ticks_executed >= limit)
        {
            data.running = false;
        }
    }

    // 0x45271a 先记录停止消息，0x45278e 移除玩家，0x45279b 最后泵一次。
    eprintln!("{SERVER_STOP_LOG_MSG}");
    let removed = data
        .module::<GraphwarGameStateManager>()
        .borrow_mut()
        .remove_all_players(&data.module::<GraphwarPlayerManager>().borrow());
    let removed_players_on_shutdown = removed.len();
    scope.during(|| data.event_handler.process_events());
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
        accepted_connections: scope.accepted(),
        stop_log: SERVER_STOP_LOG_MSG.to_string(),
        final_room_info,
    }
}

#[inline(always)]
fn handle_server_control_command<L: ServerListener>(
    data: &mut GameServerData,
    cmd: &str,
    last_level: &mut Option<String>,
) {
    use crate::graphwar_level_manager::GraphwarLevelManager;
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use crate::graphwar_tick_handler::GraphwarTickHandler;
    use crate::graphwar_turn_manager::TurnMode;

    if cmd == SERVER_STOP_CMD {
        data.running = false;
    } else if cmd.starts_with(SERVER_LEVEL_PREFIX) {
        // 0x452379..0x452419。首个占用桶的连接，0x499afe 还要求该连接已有玩家。
        let connections = data.module::<GraphwarServerConnectionHandler<L>>();
        let Some(owner) = connections.borrow().get_client_id() else {
            return;
        };
        if GraphwarLevelManager::setup_level(
            cmd,
            owner,
            &data.modules,
            &data.event_queue,
            &mut data.event_handler,
        ) {
            *last_level = Some(cmd.to_string());
        }
    } else if let Some(new_name) = cmd.strip_prefix(SERVER_NAME_PREFIX) {
        data.default_name = new_name.to_owned();
        data.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_name(new_name.to_owned());
    } else if cmd == SERVER_RESET_MODES_CMD {
        let modes = data.module::<GraphwarModeManager>();
        let turns = data.module::<TurnManager>();
        let tick = data.module::<GraphwarTickHandler>();
        modes.borrow_mut().set_time_mode(TimeMode::Timer1m);
        modes.borrow_mut().set_axis_mode(AxisMode::EveryUnit);
        modes
            .borrow_mut()
            .set_function_mode(FunctionMode::NormalFunction);
        turns.borrow_mut().set_turn_mode(TurnMode::SequentialTurns);
        // 0x451f5b 只清 RcInner +0x58 的四字节计数，保留已累计的 Duration。
        tick.borrow_mut().set_tick(0);
        let state = data.module::<GraphwarGameStateManager>();
        state.borrow_mut().set_state(GameState::Setup);
        state.borrow_mut().set_name(data.default_name.clone());
        state.borrow_mut().set_lock(false);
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

    #[test]
    fn stop_joins_even_after_a_failed_send_and_does_not_rethrow_a_panic() {
        let mut server = GraphwarGameServer::new(None, false);
        let (tx, rx) = mpsc::channel();
        server.start_on(move |channels| {
            drop(channels);
            tx.send(()).unwrap();
            panic!("worker failure");
        });
        rx.recv().unwrap();
        server.stop();
        assert!(server.thread.is_none());
        server.stop();
    }
}

#[cfg(test)]
mod f3_room_info_update_tests {
    use super::*;
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use crate::graphwar_turn_manager::TurnMode;

    /// 使用完整服务器容器，在连接管理器里设置本地端口，并直接调用更新闭包。
    struct Fixture {
        data: GameServerData,
        update: RoomInfoUpdate,
        game_state_manager: Rc<RefCell<GraphwarGameStateManager>>,
        player_manager: Rc<RefCell<GraphwarPlayerManager>>,
        mode_manager: Rc<RefCell<GraphwarModeManager>>,
        turn_manager: Rc<RefCell<TurnManager>>,
        state: Arc<Mutex<bool>>,
        room_info: Arc<Mutex<GameInfo>>,
    }

    fn fixture() -> Fixture {
        let mut gsm = GraphwarGameStateManager::default();
        gsm.game_name = "Alpha".into();
        gsm.lock = true;
        gsm.state = GameState::WaitingForFunctions;
        let game_state_manager = Rc::new(RefCell::new(gsm));
        let player_manager = Rc::new(RefCell::new(GraphwarPlayerManager::default()));
        player_manager.borrow_mut().add_player(1, 10);
        player_manager.borrow_mut().add_player(2, 20);
        let mode_manager = Rc::new(RefCell::new(GraphwarModeManager::with_modes(
            AxisMode::OnlyMain,
            FunctionMode::DiffEqFunction,
            TimeMode::Timer2m,
        )));
        let turn_manager = Rc::new(RefCell::new(TurnManager::default()));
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

        let state = Arc::new(Mutex::new(false));
        let room_info = Arc::new(Mutex::new(GameInfo::default()));
        let mut data = GameServerData::new(
            Rc::clone(&modules),
            Arc::clone(&state),
            Arc::clone(&room_info),
        );
        let connection = GraphwarServerConnectionHandler::new(
            &mut GraphwarEventHandler::default(),
            data.event_queue.clone(),
            Rc::downgrade(&modules),
            TcpListener::bind("127.0.0.1:0").unwrap(),
            false,
        );
        connection.borrow_mut().local_port = 35245;
        modules.borrow_mut().add_module(connection);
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
        assert_eq!(info.address.to_string(), "[::1]:35245");
        assert_eq!(info.axis_mode, AxisMode::OnlyMain);
        assert_eq!(info.function_mode, FunctionMode::DiffEqFunction);
        assert_eq!(info.turn_mode, TurnMode::SimultaneousTurns);
        assert_eq!(info.time_mode, TimeMode::Timer2m);
        assert!(info.locked);
        drop(info);

        // 捕获 `+0x08` 的"有更新"字节：每次整播都置 1。
        assert!(*f.state.lock().unwrap());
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
            gsm.game_name = "Beta".into();
            gsm.lock = false;
            gsm.state = GameState::ExecutingResults;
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

        // ② 连接管理器提供新端口，共享更新位从 false 起步。
        {
            f.data.module::<GraphwarServerConnectionHandler>().borrow_mut().local_port = 40000;
            *f.state.lock().unwrap() = false;
        }

        // ③ 第二次触发。
        f.update.call();

        let info = f.room_info.lock().expect("GameInfo");
        assert_eq!(info.room_name, "Beta");
        assert_eq!(info.game_state, GameState::ExecutingResults);
        assert_eq!(info.current_player_count, 5);
        assert_eq!(info.address.to_string(), "[::1]:40000");
        assert_eq!(info.axis_mode, AxisMode::EveryFive);
        assert_eq!(info.function_mode, FunctionMode::NormalFunction);
        assert_eq!(info.turn_mode, TurnMode::SequentialTurns);
        assert_eq!(info.time_mode, TimeMode::TimerInf);
        assert!(!info.locked);
        drop(info);

        assert!(*f.state.lock().unwrap());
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
