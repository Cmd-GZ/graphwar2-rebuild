//! Embedded local game server thread, 20-manager 60 Hz event loop, room info snapshot publisher,
//! and standalone single-connection match server harness.

use crate::_scaffold::rng::ChaCha12;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_game_state_manager::{GraphwarGameState as GameState, GraphwarGameStateManager};
use crate::graphwar_mode_manager::GraphwarModeManager;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_server_connection_handler::{GraphwarServerConnectionHandler, ServerListener};
use crate::graphwar_turn_manager::TurnManager;

use std::cell::RefCell;
use std::net::{IpAddr, SocketAddr, TcpListener};
use std::rc::Rc;
use std::str::FromStr;
use std::sync::{mpsc, Arc, Mutex};
#[cfg(not(feature = "player-build"))] #[doc(hidden)] pub use crate::_scaffold::re_meta::graphwar_game_server::*;
#[cfg(not(feature = "player-build"))] pub use standalone_harness::*;
#[cfg(not(feature = "player-build"))] mod standalone_harness {
    use crate::_scaffold::{protocol::{parse_message, Frame, RawMessage}, rng::ChaCha12};
    use crate::game::{AiConfig, Match, PopScope, TurnStart};
    use crate::graphwar_function_evolutionator::VarMode;
    use crate::graphwar_level_generator;
    use crate::graphwar_shot_calculator::settle::Target;
    use crate::graphwar_turn_manager::{SkipReason, Team};
    use crate::server::{on_new_connection, on_tick_request, RoomState};
    use std::io::{Read, Write}; use std::net::{TcpListener, TcpStream}; use std::time::Instant;

/// Configuration for the standalone single-connection match server harness.
pub struct Config {
    pub addr: String,
    pub room_name: String,
    pub time_mode: String,
    pub seed: [u8; 32],
    /// Number of soldiers spawned per team.
    pub per_team: usize,
    /// Explicit player turn order; empty falls back to roster construction order.
    pub player_order: Vec<i64>,
    /// Player IDs controlled by server-side AI evolution.
    pub bot_players: Vec<i64>,
    /// Bot difficulty tier (`1..=6`).
    pub ai_level: u8,
    /// Variable mode used by AI function evolution.
    pub ai_mode: VarMode,
    /// Per-turn wall-clock budget in seconds for AI evolution (`None` for unlimited deterministic runs).
    pub ai_budget_secs: Option<f64>,
    /// Population persistence scope across turns.
    pub ai_pop_scope: PopScope,
    /// Turn scheduling mode (`"SequentialTurns"` or `"SimultaneousTurns"`).
    pub turn_mode: String,
    /// Optional tick timeout for simultaneous turn submission collection.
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
            ai_budget_secs: Some(crate::graphwar_function_evolutionator::GAME_TIME_BUDGET_SECS),
            ai_pop_scope: PopScope::default(),
            turn_mode: "SequentialTurns".into(),
            sim_turn_timeout_ticks: None,
        }
    }
}

/// Base player ID assigned to the first connected client in the standalone match harness.
pub const FIRST_PLAYER_ID: i64 = 229;

/// Per-soldier coordinates and current expression string in the standalone match harness.
struct PlayerState {
    player_id: i64,
    soldier_id: i64,
    x: f64,
    y: f64,
    function: String,
}

/// Out-of-band turn announcement and AI evolution log entry for harness tests.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TurnRecord {
    /// Player scheduled for this turn slot.
    pub player_id: i64,
    /// Announced `soldier_id` (`None` if skipped, `Some(0)` if eliminated).
    pub soldier_id: Option<i64>,
    /// Reason no `TurnInfo` was emitted (`Some` only when `soldier_id` is `None`).
    pub skip_reason: Option<SkipReason>,
    /// Firing direction determined by the player's team.
    pub flip: Option<bool>,
    /// Whether AI evolution ran for this soldier on this turn.
    pub evolved: bool,
    /// Number of prefix tokens written into the soldier's AI slot (`0` if not evolved).
    pub function_tokens: usize,
    /// Formatted expression string produced by AI evolution (`None` if not evolved).
    pub function_text: Option<String>,
    /// Vertical-offset-adjusted expression string computed at the shooter's position.
    pub corrected: Option<String>,
}

impl TurnRecord {
    fn from_start(m: &Match, player_id: i64, st: &TurnStart) -> Self {
        let announced = st.decision.broadcast();
        let function_text = st.evolution.as_ref().map(|e| crate::math_function::to_text(&e.tokens));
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

/// Accumulated turn log across a standalone match session.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct TurnLog {
    pub records: Vec<TurnRecord>,
}

impl TurnLog {
    /// Sequence of `(player_id, soldier_id)` announcements actually broadcast (`soldier_id` may be `0`).
    pub fn announced(&self) -> impl Iterator<Item = (i64, i64)> + '_ {
        self.records.iter().filter_map(|r| r.soldier_id.map(|s| (r.player_id, s)))
    }

    /// Soldier IDs for which AI evolution executed, in chronological order.
    pub fn evolved_soldiers(&self) -> Vec<i64> {
        self.records.iter().filter(|r| r.evolved).filter_map(|r| r.soldier_id).collect()
    }
}

/// Bind a TCP listener, accept a single client connection, and serve the match to completion.
///
/// Setting `GW2_MATCH_SEED=<u64>` overrides `cfg.seed` for deterministic end-to-end tests.
pub fn run(mut cfg: Config) -> std::io::Result<String> {
    if let Ok(raw) = std::env::var("GW2_MATCH_SEED") {
        let raw = raw.trim().to_string();
        if let Ok(v) = raw.parse::<u64>() {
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
        return Ok(None);
    }
    let len = u16::from_be_bytes(hdr) as usize;
    let mut buf = hdr.to_vec();
    buf.resize(2 + len, 0);
    sock.read_exact(&mut buf[2..])?;
    let payload = Frame::decode(&buf).map(|(f, _)| f.payload);
    Ok(payload.and_then(|p| parse_message(&p)))
}

/// Serve a complete single-connection match over an established `TcpStream`.
pub fn serve_stream(sock: &mut TcpStream, cfg: &Config) -> std::io::Result<()> {
    serve(sock, cfg, String::new()).map(|_| ())
}

/// Same as [`serve_stream`], returning the recorded [`TurnLog`] on completion.
pub fn serve_stream_logged(sock: &mut TcpStream, cfg: &Config) -> std::io::Result<TurnLog> {
    serve(sock, cfg, String::new()).map(|(_, log)| log)
}

/// Advance `*at` modulo `order.len()` until an active shooter is found or all players are exhausted.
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
        let st = m.begin_next_turn(pid, false, now_ms, time_mode);
        log.records.push(TurnRecord::from_start(m, pid, &st));
        let announced = st.decision.broadcast();
        messages.extend(st.messages);
        match announced {
            Some((p, sid)) if sid != 0 => {
                return Advance { messages, current: Some((p, sid)) };
            }
            Some(_) => continue,
            None => continue,
        }
    }
    Advance { messages, current: None }
}

struct Advance {
    messages: Vec<String>,
    current: Option<(i64, i64)>,
}

/// Return the evolved AI expression text for a bot soldier, or `None` for human players.
fn ai_text_of(m: Option<&Match>, player_id: i64, soldier_id: i64) -> Option<String> {
    let m = m?;
    if !m.is_bot(player_id) {
        return None;
    }
    m.ai_function_text(soldier_id)
}

/// Accepted shot awaiting batch resolution during a simultaneous turn.
#[derive(Debug, Clone)]
struct SimShot {
    soldier_id: i64,
    x0: f64,
    y0: f64,
    flip: bool,
    function: String,
}

/// Collection state for a simultaneous-turn round.
struct SimRound {
    col: crate::graphwar_turn_manager::RoundCollection<SimShot>,
    /// Mapping from `player_id` to the active `soldier_id` announced for this round.
    shooters: std::collections::BTreeMap<i64, i64>,
}

impl SimRound {
    fn should_resolve(&self, now_tick: i64) -> bool {
        self.col.should_resolve(now_tick)
    }

    fn submit(&mut self, player_id: i64, shot: SimShot) -> crate::graphwar_turn_manager::SubmitResult {
        self.col.submit(player_id, shot)
    }
}

/// Announce all active shooters for a simultaneous turn and initialize its [`SimRound`] collector.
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

/// Step every integer tick from the current execution tick through the scheduled deadline so
/// queued death and crater buckets commit before `end_turn()`.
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

/// Resolve all collected shots for a simultaneous round, commit scheduled execution ticks,
/// and begin the next simultaneous round unless `EndingGame` was reached.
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
    let mut current: Option<(i64, i64)> = None;
    let mut sim: Option<SimRound> = None;
    let mut order: Vec<i64> = Vec::new();
    let mut at: usize = 0;
    let mut log = TurnLog::default();
    let mut started = false;
    let mut my_connection_id: i64 = 228;

    while let Some(frame) = read_frame(sock)? {
        let kind = frame.kind.clone();
        eprintln!("RECV {}", kind);
        match kind.as_str() {
            "NewConnectionRequest" => {
                let msgs = on_new_connection(&room, 228);
                send(sock, &msgs)?;
            }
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

                let constructed: Vec<i64> = rosters.iter().map(|r| r.0).collect();
                let wanted: Vec<i64> = if cfg.player_order.is_empty() {
                    constructed.clone()
                } else {
                    cfg.player_order.iter().copied().filter(|p| constructed.contains(p)).collect()
                };
                order = if wanted.is_empty() { constructed.clone() } else { wanted };
                let mut seen = std::collections::BTreeSet::new();
                order.retain(|p| seen.insert(*p));

                for (pid, team_id, sids) in &rosters {
                    let team = Team::from_id(*team_id).expect("graphwar_game_server only generates teams 1 and 2");
                    m2.register_player(*pid, team, sids);
                }
                for pid in &cfg.bot_players {
                    if order.contains(pid) {
                        m2.set_bot(*pid);
                    }
                }
                m = Some(m2);

                at = order.len() - 1;
                let Some(mref) = m.as_mut() else { continue };
                if cfg.turn_mode == "SimultaneousTurns" {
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
                    break;
                }
            }
            "FunctionUpdateRequest" => {
                if let Some(pid) = crate::_scaffold::protocol::get_int(&frame, "player_id") {
                    let f = crate::_scaffold::protocol::get_str(&frame, "function").unwrap_or_default();
                    let mut any = false;
                    for p in players.iter_mut().filter(|p| p.player_id == pid) {
                        p.function = f.clone();
                        any = true;
                    }
                    if !any {
                        eprintln!("UPDATE_UNKNOWN_PLAYER pid={}", pid);
                    }
                    let owner = match current {
                        Some((p, s)) if p == pid => s,
                        _ => pid,
                    };
                    let text = ai_text_of(m.as_ref(), pid, owner).unwrap_or(f);
                    send(sock, &[crate::_scaffold::protocol::emit_function_info(owner, &text, None)])?;
                }
            }
            "FunctionFireRequest" => {
                let Some(pid) = crate::_scaffold::protocol::get_int(&frame, "player_id") else { continue };

                if let Some(round) = sim.as_mut() {
                    let Some(mref) = m.as_mut() else { continue };
                    let Some(&soldier) = round.shooters.get(&pid) else {
                        eprintln!("NOT_ANNOUNCED pid={pid}");
                        continue;
                    };
                    let client_function = players
                        .iter()
                        .find(|p| p.player_id == pid)
                        .map(|p| p.function.clone())
                        .unwrap_or_default();
                    let Some(t) = mref.soldiers.iter().find(|s| s.id == soldier) else {
                        eprintln!("SOLDIER_DEAD {soldier}");
                        continue;
                    };
                    let (x0, y0) = (t.x, t.y);
                    let flip = mref.turns().flip_for(pid).unwrap_or(false);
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
                        eprintln!("WAITING {:?}", round.col.waiting_on());
                        continue;
                    }
                    let taken = sim.take().expect("sim was just checked as Some");
                    let (out, next) =
                        resolve_sim_round(mref, taken, &order, &mut log, cfg, now);
                    let annihilated = out.iter().any(|s| s.contains("EndingGame"));
                    send(sock, &out)?;
                    if annihilated {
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
                let flip = mref
                    .turns()
                    .flip_for(pid)
                    .unwrap_or_else(|| panic!("player {pid} should already be registered in TurnManager"));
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
                let adv = advance(mref, &order, &mut at, &mut log, now_ms(), &cfg.time_mode);
                send(sock, &adv.messages)?;
                current = adv.current;
                if current.is_none() {
                    break;
                }
            }
            _ => {}
        }
    }
    eprintln!("DONE");
    Ok((addr, log))
}
}

/// Error message logged when the server thread exits before sending its bound port.
pub const SERVER_THREAD_DIED: &str = "Server thread died before reporting port.";

/// Prefix logged when the server thread fails to bind its TCP listener.
pub const SERVER_BIND_FAILED_PREFIX: &str = "Server failed to bind: ";

/// Source file and line prefix formatted into `get_server_port` error logs.
pub const LOG_FMT_FILE_LINE: &str = "src/graphwar_game_server.rs:175";

/// Thread name used when no explicit port is requested (`None`).
pub const AUTO_THREAD_NAME: &str = "room-auto";

/// Thread name prefix used when an explicit port is requested (`room-<port>`).
pub const THREAD_NAME_PREFIX: &str = "room-";

/// Panic message emitted if `std::thread::Builder::spawn` fails for the game server thread.
pub const SPAWN_FAILED_MSG: &str = "Failed to spawn game server thread";

/// Control channel command payload exchanged between [`GraphwarGameServer`] and [`game_server_thread`].
#[derive(Debug, PartialEq, Eq)]
#[repr(transparent)]
pub struct RxTxData(pub String);

impl From<&str> for RxTxData {
    fn from(command: &str) -> Self {
        Self(command.to_owned())
    }
}

/// Host handle owning the embedded game server thread, control channels, port handoff, and shared `GameInfo`.
#[repr(C)]
pub struct GraphwarGameServer {
    pub to_server: Option<mpsc::Sender<RxTxData>>,
    pub from_server: Option<mpsc::Receiver<RxTxData>>,
    pub port_rx: Option<mpsc::Receiver<Result<u16, String>>>,
    /// Last room name passed to [`Self::set_name`].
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

    /// Spawn the embedded [`game_server_thread`] and install its control and port channels.
    pub fn start(&mut self, config: ServerThreadConfig) {
        self.start_on(move |channels| {
            game_server_thread(config, channels);
        });
    }

    /// Spawn the server thread with a custom worker body while sharing channel and thread setup.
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

    /// Store `name` locally and send a `name_<name>` control command if the server is running.
    pub fn set_name(&mut self, name: &str) {
        self.name = name.to_owned();
        if let Some(tx) = &self.to_server {
            let _ = tx.send(RxTxData(format!("{SERVER_NAME_PREFIX}{name}")));
        }
    }

    /// Send a `reset_modes` command to reset modes, tick counter, lock state, and room name.
    pub fn reset_modes(&self) {
        if let Some(tx) = &self.to_server {
            let _ = tx.send(SERVER_RESET_MODES_CMD.into());
        }
    }

    /// Check whether `room_info` has been updated since the last consumed read.
    pub fn is_game_info_updated(&self) -> bool {
        *self.room_state.lock().expect("room update mutex poisoned")
    }

    /// Clone the current [`GameInfo`] snapshot, clearing the update flag unless `keep_updated` is true.
    pub fn get_game_info(&self, keep_updated: bool) -> GameInfo {
        let mut updated = self.room_state.lock().expect("room update mutex poisoned");
        if !keep_updated {
            *updated = false;
        }
        let info = self.room_info.lock().expect("GameInfo mutex poisoned");
        let result = info.clone();
        drop(updated);
        drop(info);
        result
    }

    /// Forward a campaign level key (such as `"level_0"`) over the server control channel.
    pub fn setup_level(&self, name: &str) -> bool {
        self.to_server.as_ref().is_some_and(|tx| tx.send(name.into()).is_ok())
    }

    /// Return the bound server port, blocking once on `port_rx` if not yet cached.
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

    /// Send `"stop"` and join the server thread if active, logging join failures without panicking.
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

/// Loopback IPv6 address literal used when publishing local room info snapshots.
pub const ROOM_INFO_LOCAL_ADDR: &str = "::1";

/// The nine events subscribed by [`GameServerData::subscribe_to_room_info_updates`] in registration order.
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

/// Thread-local server state holding the 20-manager container, event queue, and shared room snapshot handles.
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

/// Run the embedded 20-manager 60 Hz game server thread until stopped.
pub fn game_server_thread(
    config: ServerThreadConfig,
    channels: ServerThreadChannels,
) -> ServerThreadSummary {
    game_server_thread_with(config, channels, |addr| TcpListener::bind(addr))
}

impl GameServerData {
    fn module<M: 'static>(&self) -> Rc<RefCell<M>> {
        self.modules.borrow().get_module().expect("server module")
    }

    /// Initialize an empty [`GameServerData`] prior to calling [`Self::assemble`].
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

    /// Construct and register all 20 server managers in order, then subscribe to room info update events.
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

    /// Subscribe a [`RoomInfoUpdate`] callback to each of the nine [`ROOM_INFO_UPDATE_EVENTS`].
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

    /// Count subscribers registered under `name` on this server's event handler.
    pub fn room_info_subscriber_count(&self, name: &str) -> usize {
        self.event_handler.subscriber_count(name)
    }
}

/// Callback environment that snapshots five server managers into the shared [`GameInfo`] mutex.
#[derive(Clone)]
pub struct RoomInfoUpdate {
    modules: Rc<RefCell<GraphwarModuleContainer>>,
    state: Arc<Mutex<bool>>,
    room_info: Arc<Mutex<GameInfo>>,
}

impl RoomInfoUpdate {
    /// Return the nine event names this publisher subscribes to in registration order.
    pub fn event_names(&self) -> &'static [&'static str] {
        &ROOM_INFO_UPDATE_EVENTS
    }

    /// Snapshot all nine [`GameInfo`] fields from the server managers and mark `state` updated.
    pub fn call(&self) {
        self.call_for::<TcpListener>();
    }

    fn call_for<L: ServerListener>(&self) {
        let (room_name, game_state, current_player_count, local_port, axis_mode, function_mode, time_mode, turn_mode, locked) = {
            let modules = self.modules.borrow();
            let game_state_manager = modules
                .get_module::<GraphwarGameStateManager>()
                .expect("GameServerData: GraphwarGameStateManager not registered");
            let game_state_manager = game_state_manager.borrow();
            let player_manager = modules
                .get_module::<GraphwarPlayerManager>()
                .expect("GameServerData: GraphwarPlayerManager not registered");
            let player_manager = player_manager.borrow();
            let connection = modules
                .get_module::<GraphwarServerConnectionHandler<L>>()
                .expect("GameServerData: GraphwarServerConnectionHandler not registered");
            let local_port = connection.borrow().local_port;
            let mode_manager = modules
                .get_module::<GraphwarModeManager>()
                .expect("GameServerData: GraphwarModeManager not registered");
            let mode_manager = mode_manager.borrow();
            let turn_manager = modules
                .get_module::<TurnManager>()
                .expect("GameServerData: GraphwarTurnManager not registered");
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

        // Acquire `state` before `room_info` in the same lock order as `get_game_info`,
        // releasing `room_info` before `state` so readers never observe a stale snapshot.
        let mut updated = self.state.lock().expect("room update mutex poisoned");
        *updated = true;

        let ip = IpAddr::from_str(ROOM_INFO_LOCAL_ADDR).expect("\"::1\" is a valid IpAddr");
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
        drop(info);
        drop(updated);
    }
}

/// Control channel stop command.
pub const SERVER_STOP_CMD: &str = "stop";
/// Control channel mode reset command.
pub const SERVER_RESET_MODES_CMD: &str = "reset_modes";
/// Control channel campaign level command prefix (`level_0`..`level_20`).
pub const SERVER_LEVEL_PREFIX: &str = "level_";
/// Control channel room name update command prefix.
pub const SERVER_NAME_PREFIX: &str = "name_";
/// Default IPv6 wildcard bind address with OS-assigned port.
pub const SERVER_DEFAULT_BIND_ADDR: &str = "[::]:0";
/// Normal server thread shutdown log message.
pub const SERVER_STOP_LOG_MSG: &str =
    "Game server thread stopping normally (self.running set to false).";
/// Log message emitted when joining the server thread fails during `stop`.
pub const SERVER_JOIN_FAILED_MSG: &str = "Failed to join server thread.";
/// Panic message emitted if the accepted server TCP stream cannot be set non-blocking.
pub const SERVER_NONBLOCKING_ERR_MSG: &str = "Cannot set server tcp stream non-blocking";
/// Periodic maintenance tick modulus (300 ticks = 5 seconds at 60 Hz).
pub const SERVER_PERIODIC_TICK_MODULO: u32 = 300;
/// Total number of managers registered into `GraphwarModuleContainer` by [`game_server_thread`].
pub const SERVER_MANAGER_COUNT: usize = 20;

/// Names of the 20 server managers in registration order.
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

/// Startup configuration for [`game_server_thread`].
#[derive(Debug, Clone)]
pub struct ServerThreadConfig {
    /// Default bind address when `requested_port` is `None`.
    pub bind_addr: String,
    /// Initial room name stored on `GraphwarGameStateManager`.
    pub room_name: String,
    /// Optional deterministic RNG seed (`None` uses thread-local randomness).
    pub seed: Option<[u8; 32]>,
    /// Whether to drive ticks via a fast non-sleeping virtual test clock.
    pub virtual_clock: bool,
    /// Optional tick limit after which the server loop exits automatically.
    pub max_ticks: Option<u32>,
    /// Optional upper bound in milliseconds for each idle sleep call (`0` = uncapped).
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

/// Channels and shared state passed into [`game_server_thread`] at spawn time.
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

/// Execution summary returned when [`game_server_thread`] exits.
#[derive(Debug, Clone)]
pub struct ServerThreadSummary {
    pub bound_port: Option<u16>,
    pub bound_addr: Option<SocketAddr>,
    pub assembled_managers: usize,
    pub room_info_subscriptions: usize,
    pub ticks_executed: u32,
    pub periodic_checks: u32,
    pub commands_handled: Vec<String>,
    pub last_level: Option<String>,
    pub removed_players_on_shutdown: usize,
    pub accepted_connections: u32,
    pub stop_log: String,
    pub final_room_info: GameInfo,
}


/// Run the game server thread using a custom listener bind callback.
#[inline(always)]
#[doc(hidden)]
pub fn game_server_thread_with<L: ServerListener>(
    config: ServerThreadConfig,
    channels: ServerThreadChannels,
    bind: impl FnOnce(&str) -> std::io::Result<L>,
) -> ServerThreadSummary {
    use crate::_scaffold::server_clock::ThreadClock;
    use std::time::Duration;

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

/// Run the game server main loop over an already bound [`ServerListener`] and [`ServerClock`].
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
    data.module::<GraphwarGameStateManager>()
        .borrow_mut()
        .game_name = config.room_name;
    let _ = channels.port_tx.send(Ok(local_port));

    let mut ticks_executed = 0u32;
    let mut periodic_checks = 0u32;
    let mut commands_handled = Vec::new();
    let mut last_level = None;
    while data.running {
        clock.before_poll(&mut data);
        let tick_handler = data.module::<GraphwarTickHandler>();
        let due = tick_handler.borrow_mut().should_tick();
        if due {
            tick_handler.borrow_mut().tick();
            ticks_executed = ticks_executed.wrapping_add(1);
            scope.during(|| data.event_handler.process_events());
            let current = data.module::<GraphwarTickHandler>().borrow().current_tick();
            if current % SERVER_PERIODIC_TICK_MODULO == 0 {
                periodic_checks = periodic_checks.wrapping_add(1);
                let players = data.module::<GraphwarPlayerManager>();
                let count = players.borrow().get_num_players();
                if count != 0 {
                    let connections = data.module::<GraphwarServerConnectionHandler<L>>();
                    drop(connections.borrow());
                    let state = data.module::<GraphwarGameStateManager>();
                    drop(state.borrow());
                }
            }
        } else {
            loop {
                let cmd = match channels.inbound.try_recv() {
                    Ok(RxTxData(cmd)) => cmd,
                    Err(mpsc::TryRecvError::Empty) => break,
                    Err(mpsc::TryRecvError::Disconnected) => {
                        // Exit cleanly if the owning GraphwarGameServer handle was dropped.
                        data.running = false;
                        break;
                    }
                };
                scope.during(|| handle_server_control_command::<L>(&mut data, &cmd, &mut last_level));
                commands_handled.push(cmd);
            }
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

    eprintln!("{SERVER_STOP_LOG_MSG}");
    let state = data.module::<GraphwarGameStateManager>();
    let removed_players_on_shutdown = {
        let mut state = state.borrow_mut();
        let before = state.removed_entities.len();
        state.remove_all_players();
        state.removed_entities.len() - before
    };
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
        tick.borrow_mut().set_tick(0);
        let state = data.module::<GraphwarGameStateManager>();
        state.borrow_mut().set_state(GameState::Setup);
        state.borrow_mut().set_name(data.default_name.clone());
        state.borrow_mut().set_lock(false);
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_server__f3_start_tests.rs"]
mod f3_start_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_server__f3_room_info_update_tests.rs"]
mod f3_room_info_update_tests;
