//! Offline match harness for a single scripted connection.
use crate::_scaffold::{
    protocol::{parse_message, Frame, RawMessage},
    rng::ChaCha12,
};
use crate::_scaffold::offline_match::{AiConfig, Match, PopScope, TurnStart};
use crate::graphwar_function_evolutionator::VarMode;
use crate::_scaffold::level_catalog;
use crate::_scaffold::shot_settle::Target;
use crate::_scaffold::turn_probe::{SkipReason, Team};
use crate::_scaffold::server::{on_new_connection, on_tick_request, RoomState};
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::time::Instant;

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
        let function_text = st
            .evolution
            .as_ref()
            .map(|e| crate::_scaffold::token::to_text(&e.tokens));
        let corrected = match (function_text.as_deref(), announced) {
            (Some(text), Some((_, sid))) => m.soldiers.iter().find(|t| t.id == sid).map(|t| {
                crate::_scaffold::sampler::corrected_text(
                    text,
                    t.x,
                    t.y,
                    st.decision.flip().unwrap_or(false),
                )
            }),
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
        self.records
            .iter()
            .filter_map(|r| r.soldier_id.map(|s| (r.player_id, s)))
    }

    /// Soldier IDs for which AI evolution executed, in chronological order.
    pub fn evolved_soldiers(&self) -> Vec<i64> {
        self.records
            .iter()
            .filter(|r| r.evolved)
            .filter_map(|r| r.soldier_id)
            .collect()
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
        return Advance {
            messages,
            current: None,
        };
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
                return Advance {
                    messages,
                    current: Some((p, sid)),
                };
            }
            Some(_) => continue,
            None => continue,
        }
    }
    Advance {
        messages,
        current: None,
    }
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
    col: crate::_scaffold::turn_probe::RoundCollection<SimShot>,
    /// Mapping from `player_id` to the active `soldier_id` announced for this round.
    shooters: std::collections::BTreeMap<i64, i64>,
}

impl SimRound {
    fn should_resolve(&self, now_tick: i64) -> bool {
        self.col.should_resolve(now_tick)
    }

    fn submit(
        &mut self,
        player_id: i64,
        shot: SimShot,
    ) -> crate::_scaffold::turn_probe::SubmitResult {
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
            if s != crate::_scaffold::turn_probe::SOLDIER_ID_NONE {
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
            if s != crate::_scaffold::turn_probe::SOLDIER_ID_NONE {
                shooters.insert(p, s);
            }
        }
    }
    (
        msgs,
        SimRound {
            col: crate::_scaffold::turn_probe::RoundCollection::new(waitlist, deadline),
            shooters,
        },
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
    let subs: Vec<crate::_scaffold::offline_match::Submission<'_>> = shots
        .iter()
        .map(|(_, s)| crate::_scaffold::offline_match::Submission {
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
                col: crate::_scaffold::turn_probe::RoundCollection::new(Vec::<i64>::new(), None),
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
                let msg = crate::_scaffold::offline_match::player_info_message(FIRST_PLAYER_ID, my_connection_id);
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
                let obstacles = level_catalog::generate(&mut next, 0);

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
                        soldiers.push(Target {
                            id,
                            x,
                            y,
                            radius: 0.5,
                        });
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
                    cfg.player_order
                        .iter()
                        .copied()
                        .filter(|p| constructed.contains(p))
                        .collect()
                };
                order = if wanted.is_empty() {
                    constructed.clone()
                } else {
                    wanted
                };
                let mut seen = std::collections::BTreeSet::new();
                order.retain(|p| seen.insert(*p));

                for (pid, team_id, sids) in &rosters {
                    let team = Team::from_id(*team_id)
                        .expect("graphwar_game_server only generates teams 1 and 2");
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
                    let f =
                        crate::_scaffold::protocol::get_str(&frame, "function").unwrap_or_default();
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
                    send(
                        sock,
                        &[crate::_scaffold::protocol::emit_function_info(
                            owner, &text, None,
                        )],
                    )?;
                }
            }
            "FunctionFireRequest" => {
                let Some(pid) = crate::_scaffold::protocol::get_int(&frame, "player_id") else {
                    continue;
                };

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
                    let shot = SimShot {
                        soldier_id: soldier,
                        x0,
                        y0,
                        flip,
                        function,
                    };
                    match round.submit(pid, shot) {
                        crate::_scaffold::turn_probe::SubmitResult::Accepted => {
                            eprintln!("COLLECTED pid={pid} soldier={soldier}");
                        }
                        other => {
                            eprintln!(
                                "SUBMIT_REJECTED pid={pid} {:?} waiting={:?}",
                                other,
                                round.col.waiting_on()
                            );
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
                    let (out, next) = resolve_sim_round(mref, taken, &order, &mut log, cfg, now);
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
                let Some((cur_pid, cur_sid)) = current else {
                    continue;
                };
                if cur_pid != pid {
                    eprintln!("NOT_YOUR_TURN pid={} current={:?}", pid, current);
                    continue;
                }
                let Some(idx) = players.iter().position(|p| p.soldier_id == cur_sid) else {
                    continue;
                };
                let (soldier, x0, y0, function) = {
                    let p = &players[idx];
                    (p.soldier_id, p.x, p.y, p.function.clone())
                };
                if !mref.soldiers.iter().any(|s| s.id == soldier) {
                    eprintln!("SOLDIER_DEAD {}", soldier);
                    continue;
                }
                let flip = mref.turns().flip_for(pid).unwrap_or_else(|| {
                    panic!("player {pid} should already be registered in TurnManager")
                });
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
