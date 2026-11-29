//! New host transport/orchestration, NOT recovered original source.
//!
//! Reuses official serde/framing, roster/mode/color/placement managers and Match.
//! Connection ownership, fair polling, ACK timeout, creation-order player rotation,
//! two-second EndingGame display and complete-layout retry are scaffold policies.
//! Kernel timing/settlement limitations remain those documented in game.rs; this
//! file does not claim an original server reconstruction or 1:1 interoperability.
use std::collections::{BTreeMap, BTreeSet, VecDeque};
use std::io::{self, Read, Write};
use std::net::{IpAddr, Ipv6Addr, Shutdown, SocketAddr, TcpListener, TcpStream};
use std::sync::{Arc, atomic::{AtomicBool, Ordering}, mpsc};
use std::thread;
use std::time::Instant;

use socket2::{Domain, Protocol, Socket, Type};
use crate::game::{Match, Submission, corrected_function_text_mode};
use crate::graphwar_event::*;
use crate::graphwar_color_manager::{GraphwarColorManager, ColorRng};
use crate::graphwar_computer_player_manager::BotProfile;
use crate::graphwar_function_evolutionator::{self as ai, Individual, SoldierEvolver, ScoringContext, VarMode};
use crate::graphwar_game_state_manager::ManagerBytes;
use crate::graphwar_level_generator::GraphwarLevelGenerator;
use crate::graphwar_campaign_control::{self as campaign_data, CampaignLevel};
use crate::graphwar_level_manager::{self as campaign_levels, GraphwarLevelManager};
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_local_player_manager::LocalPlayerProfile;
use crate::graphwar_mode_manager::{GraphwarModeManager, AxisMode, FunctionMode, TimeMode};
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_remote_event_handler::GraphwarRemoteEventHandler;
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_team_manager::{TeamTable, GraphwarTeam};
use crate::graphwar_turn_manager::Team;
use crate::graphwar_shot_calculator::settle::{Target, ShotOutcome};
use crate::server::RoomState;
use crate::turnstate::GameState;
use super::rng::{ChaCha12, seed_from_os};

type Event = GraphwarEvent;
const MAX_PEERS: usize = 64;
const MAX_PLAYERS: usize = 10;
const MAX_SOLDIERS: usize = 5; // UI has five slots; original hard bound remains unverified.
const MAX_QUEUED: usize = 1 << 20;
const ACK_TIMEOUT_MS: i64 = 10_000; // Host policy; original timeout units are unresolved.

#[derive(Clone)]
pub struct HostConfig {
    pub seed: [u8; 32],
    /// Bootstrap policy; official captured rosters contain two initial soldiers.
    pub initial_soldiers: usize,
    pub bot_budget_secs: f64,
}
impl Default for HostConfig {
    fn default() -> Self {
        Self { seed: seed_from_os(), initial_soldiers: 2, bot_budget_secs: ai::GAME_TIME_BUDGET_SECS }
    }
}

struct Peer {
    stream: TcpStream,
    joined: bool,
    gsm_admitted: bool,
    closing: bool,
    eof: bool,
    overflow: bool,
    input: Vec<u8>,
    output: VecDeque<Vec<u8>>,
    written: usize,
    queued: usize,
}
impl Peer {
    fn new(stream: TcpStream) -> io::Result<Self> {
        stream.set_nonblocking(true)?;
        stream.set_nodelay(true)?;
        Ok(Self { stream, joined: false, gsm_admitted: false, closing: false, eof: false, overflow: false,
            input: Vec::new(), output: VecDeque::new(), written: 0, queued: 0 })
    }
    fn queue(&mut self, bytes: &[u8]) {
        if self.queued + bytes.len() > MAX_QUEUED { self.overflow = true; return; }
        self.queued += bytes.len();
        self.output.push_back(bytes.to_vec());
    }
    fn read_messages(&mut self) -> io::Result<Vec<Event>> {
        let mut buffer = [0u8; 8192];
        for _ in 0..8 {
            match self.stream.read(&mut buffer) {
                Ok(0) => { self.eof = true; break; }
                Ok(n) => {
                    self.input.extend_from_slice(&buffer[..n]);
                    if self.input.len() > MAX_QUEUED { return Err(io::ErrorKind::InvalidData.into()); }
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) => return Err(e),
            }
        }
        let mut messages = Vec::new();
        let mut used = 0;
        while self.input.len() - used >= 2 && messages.len() < 64 {
            let size = crate::graphwar_stream_buffer::decode_len([self.input[used], self.input[used + 1]]) as usize;
            if size > crate::graphwar_stream_buffer::MAX_MESSAGE_LEN {
                return Err(io::Error::new(io::ErrorKind::InvalidData, "Message too large"));
            }
            if self.input.len() - used < size + 2 { break; }
            let event = serde_json::from_slice(&self.input[used + 2..used + size + 2])
                .map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))?;
            messages.push(event);
            used += size + 2;
        }
        self.input.drain(..used);
        Ok(messages)
    }
    fn flush(&mut self) -> io::Result<()> {
        for _ in 0..128 {
            let Some(front) = self.output.front() else { break };
            match self.stream.write(&front[self.written..]) {
                Ok(0) => return Err(io::ErrorKind::WriteZero.into()),
                Ok(n) => {
                    self.written += n;
                    self.queued -= n;
                    if self.written == front.len() { self.output.pop_front(); self.written = 0; }
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) => return Err(e),
            }
        }
        Ok(())
    }
}

struct Player {
    soldiers: Vec<u32>,
    profile: LocalPlayerProfile,
    rank: Option<i64>,
    bot: Option<u32>,
}
#[derive(Clone)]
struct OwnedShot { owner: i64, text: String, x: f64, y: f64, flip: bool }
impl OwnedShot {
    fn submission(&self) -> Submission<'_> {
        Submission { owner_id: self.owner, function_text: &self.text, x0: self.x, y0: self.y, flip: self.flip }
    }
}
struct Calculation { game: Match, shots: Vec<OwnedShot>, outcomes: Vec<ShotOutcome> }
struct CalculationWorker { receiver: mpsc::Receiver<Calculation>, cancel: Arc<AtomicBool> }
struct BotResult { text: String, survivors: Vec<Individual> }
struct BotWorker {
    player: u32, soldier: i64, round: u64,
    receiver: mpsc::Receiver<BotResult>, cancel: Arc<AtomicBool>,
}

struct Campaign {
    level: &'static CampaignLevel,
    human: Option<u32>,
    ended: bool,
    completed: bool,
    turns: i64,
    winner: Option<u8>,
}

pub struct HostServer {
    listener: Option<TcpListener>,
    address: SocketAddr,
    info: GameInfoPayload,
    config: HostConfig,
    campaign: Option<Campaign>,
    target_manager: GraphwarTargetManager,
    rng: ChaCha12,
    elapsed: f64,
    last_dispatched_tick: i64,
    next_id: u32,
    peers: BTreeMap<u32, Peer>,
    ownership: GraphwarPlayerManager,
    players: BTreeMap<u32, Player>,
    teams: TeamTable,
    soldier_table: SoldierTable,
    colors: GraphwarColorManager,
    modes: GraphwarModeManager,
    game: Option<Match>,
    positions: BTreeMap<i64, Target>,
    circles: Vec<AddObstacleEvent>,
    holes: Vec<DestroyObstacleEvent>,
    alive: BTreeMap<i64, bool>,
    life_commit_ticks: BTreeMap<i64, u32>,
    function_info: BTreeMap<i64, FunctionInfoEvent>,
    function_points: BTreeMap<i64, FunctionPointsEvent>,
    function_active: BTreeMap<i64, FunctionActiveEvent>,
    active: Vec<(u32, i64, bool)>, // announced player, selected soldier, direction
    fired: BTreeSet<u32>,
    rotation: usize,
    round: u64,
    deadline: Option<i64>,
    calculation: Option<CalculationWorker>,
    pending: Option<Calculation>,
    awaiting_ack: BTreeSet<u32>,
    sync_started: i64,
    execution_until: Option<u32>,
    ending_until: Option<i64>,
    bot_workers: Vec<BotWorker>,
    bot_populations: BTreeMap<i64, Vec<Individual>>,
}

struct ColorWords<'a>(&'a mut ChaCha12);
impl ColorRng for ColorWords<'_> {
    fn next_u64(&mut self) -> u64 { self.0.next_u64() }
    fn next_u8(&mut self) -> u8 { self.0.next_u64() as u8 }
}

fn team_name(team: GraphwarTeam) -> String {
    match team { GraphwarTeam::Team1 => "Team1", GraphwarTeam::Team2 => "Team2" }.into()
}
fn runtime_team(team: GraphwarTeam) -> Team {
    match team { GraphwarTeam::Team1 => Team::One, GraphwarTeam::Team2 => Team::Two }
}
fn frame(event: &Event) -> Vec<u8> {
    let payload = serde_json::to_vec(event).expect("official event serializes");
    let mut bytes = crate::graphwar_stream_buffer::encode_len(payload.len()).expect("bounded event").to_vec();
    bytes.extend(payload);
    bytes
}

impl HostServer {
    pub fn bind(bind_addr: &str, port: u16) -> io::Result<Self> {
        Self::bind_with_config(bind_addr, port, HostConfig::default())
    }
    /// Wildcard IPv6 accepts IPv6 and IPv4 on the same TCP port.
    pub fn bind_with_config(bind_addr: &str, port: u16, config: HostConfig) -> io::Result<Self> {
        let ip: IpAddr = if bind_addr.is_empty() { IpAddr::V6(Ipv6Addr::UNSPECIFIED) }
            else { bind_addr.trim_matches(['[', ']']).parse()
                .map_err(|_| io::Error::new(io::ErrorKind::InvalidInput, "invalid bind IP address"))? };
        let address = SocketAddr::new(ip, port);
        let socket = Socket::new(if address.is_ipv6() { Domain::IPV6 } else { Domain::IPV4 },
                                 Type::STREAM, Some(Protocol::TCP))?;
        if address.is_ipv6() { socket.set_only_v6(false)?; }
        socket.bind(&address.into())?;
        socket.listen(128)?;
        socket.set_nonblocking(true)?;
        let listener: TcpListener = socket.into();
        let address = listener.local_addr()?;
        let mut connect = address;
        if address.ip().is_unspecified() {
            connect.set_ip(if address.is_ipv6() { IpAddr::V6(Ipv6Addr::LOCALHOST) }
                else { IpAddr::V4(std::net::Ipv4Addr::LOCALHOST) });
        }
        let info = GameInfoPayload {
            room_name: "Graphwar Game".into(), game_state: "Setup".into(),
            current_player_count: 0, address: connect.to_string(),
            axis_mode: "EveryUnit".into(), function_mode: "NormalFunction".into(),
            turn_mode: "SequentialTurns".into(), time_mode: "Timer1m".into(), locked: false,
        };
        Ok(Self { listener: Some(listener), address, info, rng: ChaCha12::from_seed(&config.seed), config,
            campaign: None, target_manager: GraphwarTargetManager::new(),
            elapsed: 0.0, last_dispatched_tick: 0, next_id: 1, peers: BTreeMap::new(), ownership: GraphwarPlayerManager::new(),
            players: BTreeMap::new(), teams: TeamTable::new(), soldier_table: SoldierTable::new(),
            colors: GraphwarColorManager::new(),
            modes: GraphwarModeManager::new(AxisMode::EveryUnit, FunctionMode::NormalFunction, TimeMode::Timer1m),
            game: None, positions: BTreeMap::new(), circles: Vec::new(), holes: Vec::new(),
            alive: BTreeMap::new(), life_commit_ticks: BTreeMap::new(), function_info: BTreeMap::new(), function_points: BTreeMap::new(),
            function_active: BTreeMap::new(), active: Vec::new(),
            fired: BTreeSet::new(), rotation: 0, round: 0, deadline: None, calculation: None,
            pending: None, awaiting_ack: BTreeSet::new(), sync_started: 0,
            execution_until: None, ending_until: None, bot_workers: Vec::new(), bot_populations: BTreeMap::new() })
    }
    /// Private authoritative campaign transport. Level indexes are zero-based.
    pub fn bind_campaign(bind_addr: &str, port: u16, level: usize) -> io::Result<Self> {
        Self::bind_campaign_with_config(bind_addr, port, level, HostConfig::default())
    }
    pub fn bind_campaign_with_config(bind_addr: &str, port: u16, level: usize, mut config: HostConfig) -> io::Result<Self> {
        let data = campaign_data::level_info(level)
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "campaign level must be 0..20"))?;
        let setup = GraphwarLevelManager::setup_level(level).expect("same validated campaign table");
        config.initial_soldiers = setup.soldiers as usize;
        let mut host = Self::bind_with_config(bind_addr, port, config)?;
        if !host.local_addr().ip().is_loopback() {
            return Err(io::Error::new(io::ErrorKind::InvalidInput, "campaign authority binds loopback only"));
        }
        let modes = campaign_levels::level_info(level).expect("same validated campaign table").modes;
        let time = TimeMode::from_level_byte(modes.time_byte).expect("recovered campaign time mode");
        host.modes = GraphwarModeManager::new(modes.axis, modes.function, time);
        host.info.room_name = data.title.into();
        host.info.axis_mode = modes.axis.as_str().into();
        host.info.function_mode = modes.function.as_str().into();
        host.info.turn_mode = modes.turns.name().into();
        host.info.time_mode = time.as_str().into();
        host.campaign = Some(Campaign { level: data, human: None, ended: false, completed: false, turns: 0, winner: None });
        Ok(host)
    }
    /// Completion is derived from the authoritative Match, never a preview hit.
    pub fn campaign_status_json(&self) -> String {
        let Some(campaign) = &self.campaign else { return "{}".into() };
        let turns = self.game.as_ref().map(|game| game.turn_count)
            .or_else(|| self.pending.as_ref().map(|pending| pending.game.turn_count)).unwrap_or(campaign.turns);
        serde_json::json!({ "level": campaign.level.index, "ended": campaign.ended,
            "completed": campaign.completed, "turns": turns, "winner": campaign.winner }).to_string()
    }
    pub fn address(&self) -> String { self.info.address.clone() }
    pub fn local_addr(&self) -> SocketAddr { self.address }
    /// Read the existing host count without advancing or replacing its clock.
    pub fn current_tick(&self) -> i64 { self.tick() }
    /// Last actual LifeInfo(false) enqueue tick in this match, not its announced deadline.
    pub fn life_commit_tick(&self, entity_id: i64) -> i64 {
        self.life_commit_ticks.get(&entity_id).copied().map(i64::from).unwrap_or(-1)
    }
    pub fn room_info_json(&self) -> String { serde_json::to_string(&self.info).expect("room info serializes") }
    pub fn stop(&mut self) {
        self.listener = None;
        for peer in self.peers.values() { let _ = peer.stream.shutdown(Shutdown::Both); }
        self.peers.clear();
        self.cancel_workers();
        self.pending = None;
        self.game = None;
        self.life_commit_ticks.clear();
    }
    fn cancel_workers(&mut self) {
        if let Some(worker) = self.calculation.take() { worker.cancel.store(true, Ordering::Relaxed); }
        for worker in self.bot_workers.drain(..) { worker.cancel.store(true, Ordering::Relaxed); }
    }
    fn id(&mut self) -> u32 {
        let id = self.next_id;
        self.next_id = self.next_id.checked_add(1).expect("entity namespace exhausted");
        id
    }
    fn now_ms(&self) -> i64 { (self.elapsed * 1000.0).round() as i64 }
    fn tick(&self) -> i64 { crate::graphwar_tick_handler::tick_at(0, 0, self.now_ms()) }
    fn setup(&self) -> bool { self.info.game_state == "Setup" }
    fn editable_setup(&self) -> bool { self.setup() && self.campaign.is_none() }
    fn leader(&self, connection: u32) -> bool {
        GraphwarRemoteEventHandler.is_leader(&self.ownership, connection)
    }
    fn owns(&self, connection: u32, player: i64) -> bool {
        u32::try_from(player).ok().and_then(|id| self.ownership.connection_of(id)) == Some(connection)
    }
    fn send(&mut self, connection: u32, event: Event) {
        if let Some(peer) = self.peers.get_mut(&connection) { peer.queue(&frame(&event)); }
    }
    fn broadcast(&mut self, event: Event) {
        match &event {
            Event::ClearObstacles(_) => { self.circles.clear(); self.holes.clear(); }
            Event::AddObstacle(obstacle) => self.circles.push(obstacle.clone()),
            Event::DestroyObstacle(hole) => self.holes.push(hole.clone()),
            Event::LifeInfo(life) => { self.alive.insert(life.entity_id, life.alive); }
            Event::FunctionInfo(function) => { self.function_info.insert(function.owner_id, function.clone()); }
            Event::FunctionPoints(points) => { self.function_points.insert(points.owner_id, points.clone()); }
            Event::FunctionActive(active) => { self.function_active.insert(active.owner_id, active.clone()); }
            Event::EntityRemoved(entity) => {
                self.alive.remove(&entity.entity_id); self.life_commit_ticks.remove(&entity.entity_id);
                self.function_info.remove(&entity.entity_id);
                self.function_points.remove(&entity.entity_id); self.function_active.remove(&entity.entity_id);
            }
            Event::GameStateInfo(state) if state.game_state == "WaitingForFunctions" => {
                self.function_points.clear(); self.function_active.clear();
            }
            _ => {}
        }
        let bytes = frame(&event);
        for peer in self.peers.values_mut().filter(|peer| peer.joined && !peer.closing) { peer.queue(&bytes); }
    }
    fn kernel_messages(&mut self, messages: Vec<String>) {
        for message in messages {
            let mut event: Event = serde_json::from_str(&message).expect("Match emits official JSON");
            if let Event::EffectInfo(effect) = &mut event { effect.effect_id = i64::from(self.id()); }
            if let Event::GameStateInfo(state) = &event { self.info.game_state = state.game_state.clone(); }
            if let Event::TurnCountInfo(turns) = &event {
                if let Some(campaign) = &mut self.campaign { campaign.turns = turns.turn_count; }
            }
            self.broadcast(event);
        }
    }
    fn state(&mut self, state: GameState) {
        self.info.game_state = state.as_str().into();
        self.broadcast(Event::GameStateInfo(GameStateInfoEvent { game_state: state.as_str().into() }));
    }

    /// One bounded nonblocking poll. All expensive AI/geometric work is off-thread.
    pub fn process(&mut self, delta: f64) -> io::Result<()> {
        if !delta.is_finite() || delta < 0.0 { return Err(io::ErrorKind::InvalidInput.into()); }
        if self.listener.is_none() { return Ok(()); }
        self.elapsed += delta;
        // Commit every original integer-tick bucket before accepting requests
        // or scheduling a new result at this frame's current tick.
        self.advance()?;
        for _ in 0..16 {
            match self.listener.as_ref().unwrap().accept() {
                Ok((stream, _)) => {
                    if self.peers.len() >= MAX_PEERS { let _ = stream.shutdown(Shutdown::Both); continue; }
                    let peer = Peer::new(stream)?;
                    let id = self.id();
                    self.peers.insert(id, peer);
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) => return Err(e),
            }
        }
        let ids: Vec<u32> = self.peers.keys().copied().collect();
        let mut incoming = Vec::new();
        let mut lost = Vec::new();
        for id in ids {
            let peer = self.peers.get_mut(&id).unwrap();
            if peer.closing { continue; }
            match peer.read_messages() {
                Ok(messages) => incoming.extend(messages.into_iter().map(|event| (id, event))),
                Err(_) => lost.push(id),
            }
        }
        for id in lost { self.disconnect(id); }
        for (id, event) in incoming {
            if self.peers.get(&id).is_some_and(|peer| !peer.closing) { self.handle(id, event)?; }
        }
        self.poll_workers()?;
        self.advance()?;
        let mut lost = Vec::new();
        for (&id, peer) in &mut self.peers {
            if peer.overflow || peer.flush().is_err() || peer.eof
                || (peer.closing && peer.output.is_empty()) { lost.push(id); }
        }
        for id in lost { self.disconnect(id); }
        Ok(())
    }

    fn handle(&mut self, connection: u32, event: Event) -> io::Result<()> {
        if let Event::NewConnectionRequest(request) = event {
            if self.peers[&connection].joined { return Ok(()); }
            // Windows remote handler compares major="2.0" only; minor is not
            // a rejection gate. Its failure is ConnectionRemoved, not VersionInfo.
            if request.major_version != crate::graphwar_client_connection_handler::NEW_CONNECTION_REQUEST_MAJOR {
                self.send(connection, Event::ConnectionRemoved(ConnectionRemovedEvent {
                    connection_id: i64::from(connection), reason: Some("Incompatible version.".into()),
                }));
                self.peers.get_mut(&connection).unwrap().closing = true;
                return Ok(());
            }
            // The original GSM only accepts new connections during unlocked Setup.
            if !self.setup() || self.info.locked
                || (self.campaign.is_some() && self.peers.iter().any(|(&id, peer)| id != connection && peer.joined))
            {
                self.send(connection, Event::ConnectionRemoved(ConnectionRemovedEvent {
                    connection_id: i64::from(connection), reason: None,
                }));
                self.peers.get_mut(&connection).unwrap().closing = true;
                return Ok(());
            }
            let admitted = self.players.len() < MAX_PLAYERS;
            let peer = self.peers.get_mut(&connection).unwrap();
            peer.joined = true;
            peer.gsm_admitted = admitted;
            self.sync(connection);
            return Ok(());
        }
        if !self.peers[&connection].joined { return Ok(()); }
        let leader = self.leader(connection);
        match event {
            Event::TickRequest(_) => self.send(connection, Event::TickReply(TickReplyEvent { current_tick: self.tick() })),
            Event::NewPlayerRequest(request) if self.setup() && request.connection_id == i64::from(connection) => {
                if !self.ownership.players_of_connection(connection).iter().any(|id| self.players.get(id).is_some_and(|p| p.bot.is_none())) {
                    if let Some(human) = self.add_player(connection, None) {
                        self.configure_campaign_roster(connection, human);
                    }
                }
            }
            Event::NewBotRequest(request) if self.editable_setup() && leader && request.connection_id == i64::from(connection) => {
                if let Ok(level) = u32::try_from(request.level) {
                    if crate::graphwar_game_client::ADD_BOT_KEYS.iter().any(|(_, value)| *value == level) {
                        self.add_player(connection, Some(level));
                    }
                }
            }
            Event::NameRequest(request) if self.owns(connection, request.entity_id) => {
                if let Some(player) = self.players.get_mut(&(request.entity_id as u32)) { player.profile.name = request.name.clone(); }
                self.broadcast(Event::NameInfo(NameInfoEvent { entity_id: request.entity_id, name: request.name }));
            }
            Event::SkinGraphicsRequest(request) if self.owns(connection, request.entity_id) => self.graphics(request.entity_id as u32, 0, request.graphics_str),
            Event::FaceGraphicsRequest(request) if self.owns(connection, request.entity_id) => self.graphics(request.entity_id as u32, 1, request.graphics_str),
            Event::HatGraphicsRequest(request) if self.owns(connection, request.entity_id) => self.graphics(request.entity_id as u32, 2, request.graphics_str),
            Event::RankRequest(request) if self.owns(connection, request.entity_id) => {
                self.players.get_mut(&(request.entity_id as u32)).unwrap().rank = request.rank;
                self.broadcast(Event::RankInfo(RankInfoEvent { entity_id: request.entity_id, rank: request.rank }));
            }
            Event::GameNameRequest(request) if self.editable_setup() && leader => {
                self.info.room_name = request.game_name.clone();
                self.broadcast(Event::GameNameInfo(GameNameInfoEvent { game_name: request.game_name }));
            }
            Event::LockRequest(request) if self.editable_setup() && leader => {
                self.info.locked = request.lock;
                self.broadcast(Event::LockInfo(LockInfoEvent { lock: request.lock }));
            }
            Event::AxisModeChangeRequest(_) if self.editable_setup() && leader => {
                self.control_match().request_axis_mode_change(GameState::Setup, &mut self.modes);
                self.info.axis_mode = self.modes.axis_mode.as_str().into();
                self.broadcast(Event::AxisModeInfo(AxisModeInfoEvent { axis_mode: self.info.axis_mode.clone() }));
            }
            Event::FunctionModeChangeRequest(_) if self.editable_setup() && leader => {
                self.control_match().request_function_mode_change(GameState::Setup, &mut self.modes);
                self.info.function_mode = self.modes.function_mode.as_str().into();
                self.broadcast(Event::FunctionModeInfo(FunctionModeInfoEvent { function_mode: self.info.function_mode.clone() }));
            }
            Event::TimeModeChangeRequest(_) if self.editable_setup() && leader => {
                self.control_match().request_time_mode_change(GameState::Setup, &mut self.modes);
                self.info.time_mode = self.modes.time_mode.as_str().into();
                self.broadcast(Event::TimeModeInfo(TimeModeInfoEvent { time_mode: self.info.time_mode.clone() }));
            }
            Event::TurnModeChangeRequest(_) if self.editable_setup() && leader => {
                // Request handler is unresolved upstream; enum toggle is explicit host policy.
                self.info.turn_mode = if self.info.turn_mode == "SequentialTurns" { "SimultaneousTurns" } else { "SequentialTurns" }.into();
                self.broadcast(Event::TurnModeInfo(TurnModeInfoEvent { turn_mode: self.info.turn_mode.clone() }));
            }
            Event::ChangeTeamRequest(request) if self.editable_setup() && (self.owns(connection, request.player_id) || leader) => self.change_team(request.player_id as u32),
            Event::AddSoldierRequest(request) if self.editable_setup() && (self.owns(connection, request.player_id) || leader) => self.add_soldier(request.player_id as u32),
            Event::RemoveSoldierRequest(request) if self.editable_setup() && (self.owns(connection, request.player_id) || leader) => {
                let pid = request.player_id as u32;
                if let Some(sid) = self.players.get(&pid).filter(|p| p.soldiers.len() > 1).and_then(|p| p.soldiers.last()).copied() {
                    self.players.get_mut(&pid).unwrap().soldiers.pop(); self.remove_soldier(sid); self.rebuild_soldier_table();
                }
            }
            Event::RemovePlayerRequest(request) if self.editable_setup() && (self.owns(connection, request.player_id) || leader) => self.remove_player(request.player_id as u32),
            Event::ChatMessageRequest(request) if self.owns(connection, request.entity_id) => {
                self.broadcast(Event::ChatMessage(ChatMessageEvent { entity_id: request.entity_id, message: request.message }));
            }
            Event::GameStartRequest(_) if self.setup() && leader => self.start_game()?,
            Event::FunctionUpdateRequest(request) if self.info.game_state == "WaitingForFunctions" && self.owns(connection, request.player_id) => {
                self.update_function(request.player_id as u32, request.function);
            }
            Event::FunctionFireRequest(request) if self.info.game_state == "WaitingForFunctions" && self.owns(connection, request.player_id) => {
                self.fire_player(request.player_id as u32)?;
            }
            Event::FunctionsCalculated(_) if self.info.game_state == "SynchronizingResults" => {
                self.awaiting_ack.remove(&connection);
                if self.awaiting_ack.is_empty() { self.execute_pending(); }
            }
            _ => {}
        }
        self.modes.take_outbox();
        Ok(())
    }

    fn room(&self) -> RoomState {
        RoomState { room_name: self.info.room_name.clone(), game_state: self.info.game_state.clone(),
            axis_mode: self.info.axis_mode.clone(), function_mode: self.info.function_mode.clone(),
            turn_mode: self.info.turn_mode.clone(), time_mode: self.info.time_mode.clone() }
    }
    fn control_match(&self) -> Match { Match::new(self.room(), Vec::new(), Vec::new(), (0, 0)) }

    fn player_events(&self, id: u32) -> Vec<Event> {
        let Some(player) = self.players.get(&id) else { return Vec::new() };
        let team = self.teams.get_team(id).unwrap();
        let mut events = vec![Event::PlayerInfo(PlayerInfoEvent { player_id: i64::from(id), connection_id: i64::from(self.ownership.connection_of(id).unwrap()) }),
            Event::TeamInfo(TeamInfoEvent { entity_id: i64::from(id), team: team_name(team) })];
        if let Some(color) = self.colors.color_of(id) {
            events.push(Event::ColorInfo(ColorInfoEvent { entity_id: i64::from(id), color: GraphwarColor { r: color.r, g: color.g, b: color.b } }));
        }
        events.push(Event::NameInfo(NameInfoEvent { entity_id: i64::from(id), name: player.profile.name.clone() }));
        events.push(Event::RankInfo(RankInfoEvent { entity_id: i64::from(id), rank: player.rank }));
        if let Some(level) = player.bot {
            events.push(Event::BotAdded(BotAddedEvent { connection_id: i64::from(self.ownership.connection_of(id).unwrap()), player_id: i64::from(id), level: i64::from(level) }));
        }
        for entity in std::iter::once(id).chain(player.soldiers.iter().copied()) {
            // A player joining an active match watches it; its new roster appears
            // in Setup and is positioned by the next full generation.
            if entity != id && !self.setup() && !self.positions.contains_key(&i64::from(entity)) { continue; }
            if entity != id {
                events.push(Event::SoldierInfo(SoldierInfoEvent { soldier_id: i64::from(entity), player_id: i64::from(id) }));
                events.push(Event::TeamInfo(TeamInfoEvent { entity_id: i64::from(entity), team: team_name(team) }));
                events.push(Event::EntityEffectInfo(EntityEffectInfoEvent { entity_id: i64::from(entity), effect_type: if player.bot.is_some() { "AshEffect" } else { "DeathEffect" }.into() }));
            }
            events.extend(graphics_events(entity, &player.profile));
        }
        events
    }
    fn sync(&mut self, connection: u32) {
        // Captured seven-event handshake order, using recovered typed serializers.
        let events = vec![Event::NewConnection(NewConnectionEvent { connection_id: i64::from(connection) }),
            Event::TurnModeInfo(TurnModeInfoEvent { turn_mode: self.info.turn_mode.clone() }),
            Event::GameStateInfo(GameStateInfoEvent { game_state: self.info.game_state.clone() }),
            Event::GameNameInfo(GameNameInfoEvent { game_name: self.info.room_name.clone() }),
            Event::AxisModeInfo(AxisModeInfoEvent { axis_mode: self.info.axis_mode.clone() }),
            Event::FunctionModeInfo(FunctionModeInfoEvent { function_mode: self.info.function_mode.clone() }),
            Event::TimeModeInfo(TimeModeInfoEvent { time_mode: self.info.time_mode.clone() })];
        for event in events {
            // At ten players the original GSM subscriber returns without its
            // state/name replies; other NewConnection subscribers still replay.
            if self.players.len() >= MAX_PLAYERS
                && matches!(&event, Event::GameStateInfo(_) | Event::GameNameInfo(_)) { continue; }
            self.send(connection, event);
        }
        let ids: Vec<u32> = self.players.keys().copied().collect();
        for id in ids { for event in self.player_events(id) { self.send(connection, event); } }
        for target in self.target_manager.targets().collect::<Vec<_>>() {
            for event in Self::target_events(target) { self.send(connection, event); }
        }
        let positions: Vec<Target> = self.positions.values().copied().collect();
        for position in positions {
            self.send(connection, Event::PosInfo(PosInfoEvent { entity_id: position.id, pos_x: position.x, pos_y: position.y, radius: position.radius }));
            let alive = self.alive.get(&position.id).copied().unwrap_or(true);
            self.send(connection, Event::LifeInfo(LifeInfoEvent { entity_id: position.id, alive }));
        }
        for circle in self.circles.clone() { self.send(connection, Event::AddObstacle(circle)); }
        for hole in self.holes.clone() { self.send(connection, Event::DestroyObstacle(hole)); }
        let turns = self.active.clone();
        for (player, soldier, _) in turns { self.send(connection, Event::TurnInfo(TurnInfoEvent { player_id: i64::from(player), soldier_id: soldier })); }
        for function in self.function_info.values().cloned().collect::<Vec<_>>() { self.send(connection, Event::FunctionInfo(function)); }
        for points in self.function_points.values().cloned().collect::<Vec<_>>() { self.send(connection, Event::FunctionPoints(points)); }
        for active in self.function_active.values().cloned().collect::<Vec<_>>() { self.send(connection, Event::FunctionActive(active)); }
        if !self.setup() && !self.active.is_empty() {
            self.send(connection, Event::EndOfTurnInfo(EndOfTurnInfoEvent { end_of_turn_tick: self.deadline.unwrap_or(0), time_mode: self.info.time_mode.clone() }));
        }
        self.send(connection, Event::TickReply(TickReplyEvent { current_tick: self.tick() }));
    }
    fn add_player(&mut self, connection: u32, bot: Option<u32>) -> Option<u32> {
        if self.players.len() >= MAX_PLAYERS { return None; }
        let id = self.id();
        let team = self.teams.pick_team();
        self.teams.add_to_team(id, team);
        self.ownership.add_player(id, connection);
        self.ownership.take_outbox();
        self.colors.add_team_color(id, team as u8, &mut ColorWords(&mut self.rng));
        self.colors.take_outbox();
        let profile = if let Some(level) = bot {
            let profile = BotProfile::new(level, self.rng.next_u64());
            LocalPlayerProfile { name: profile.name.into(), skin: profile.skin.into(), face: profile.face.into(), hat: profile.hat.into() }
        } else { LocalPlayerProfile::default() };
        self.players.insert(id, Player { soldiers: Vec::new(), profile, rank: if bot.is_some() { None } else { Some(0) }, bot });
        self.info.current_player_count = self.players.len() as i64;
        // Publish identity before its soldier/profile metadata.
        for event in self.player_events(id) { self.broadcast(event); }
        for _ in 0..self.config.initial_soldiers.min(MAX_SOLDIERS) { self.add_soldier(id); }
        Some(id)
    }
    fn configure_campaign_roster(&mut self, connection: u32, human: u32) {
        let Some(campaign) = self.campaign.as_mut() else { return };
        if campaign.human.is_some() { return; }
        campaign.human = Some(human);
        let setup = GraphwarLevelManager::setup_level(campaign.level.index as usize).unwrap();
        if let Some(level) = setup.bot { self.add_player(connection, Some(level)); }
        for _ in 0..setup.targets {
            let target = self.id();
            self.target_manager.add_target(target);
            self.teams.add_to_team(target, GraphwarTeam::Team2);
            for event in Self::target_events(target) { self.broadcast(event); }
        }
    }
    fn target_events(target: u32) -> Vec<Event> {
        let target_id = i64::from(target);
        vec![Event::TargetInfo(TargetInfoEvent { target_id }),
            Event::TeamInfo(TeamInfoEvent { entity_id: target_id, team: "Team2".into() }),
            Event::NameInfo(NameInfoEvent { entity_id: target_id, name: "target".into() }),
            Event::SkinGraphicsInfo(SkinGraphicsInfoEvent { entity_id: target_id, graphics_str: "target".into() }),
            Event::EntityEffectInfo(EntityEffectInfoEvent { entity_id: target_id, effect_type: "SparkEffect".into() })]
    }
    fn add_soldier(&mut self, player: u32) {
        let Some(roster) = self.players.get(&player) else { return };
        if roster.soldiers.len() >= MAX_SOLDIERS { return; }
        let id = self.id();
        self.soldier_table.add_soldier(id, player);
        self.teams.add_to_team(id, self.teams.get_team(player).unwrap());
        let roster = self.players.get_mut(&player).unwrap();
        roster.soldiers.push(id);
        let profile = roster.profile.clone();
        let effect = if roster.bot.is_some() { "AshEffect" } else { "DeathEffect" };
        if !self.setup() { return; }
        self.broadcast(Event::SoldierInfo(SoldierInfoEvent { soldier_id: i64::from(id), player_id: i64::from(player) }));
        self.broadcast(Event::TeamInfo(TeamInfoEvent { entity_id: i64::from(id), team: team_name(self.teams.get_team(player).unwrap()) }));
        self.broadcast(Event::EntityEffectInfo(EntityEffectInfoEvent { entity_id: i64::from(id), effect_type: effect.into() }));
        for event in graphics_events(id, &profile) { self.broadcast(event); }
    }
    fn graphics(&mut self, player: u32, layer: u8, graphics: String) {
        let Some(roster) = self.players.get_mut(&player) else { return };
        match layer { 0 => roster.profile.skin = graphics.clone(), 1 => roster.profile.face = graphics.clone(), _ => roster.profile.hat = graphics.clone() }
        let entities: Vec<u32> = std::iter::once(player).chain(roster.soldiers.iter().copied()).collect();
        for entity in entities {
            let entity_id = i64::from(entity);
            self.broadcast(match layer {
                0 => Event::SkinGraphicsInfo(SkinGraphicsInfoEvent { entity_id, graphics_str: graphics.clone() }),
                1 => Event::FaceGraphicsInfo(FaceGraphicsInfoEvent { entity_id, graphics_str: graphics.clone() }),
                _ => Event::HatGraphicsInfo(HatGraphicsInfoEvent { entity_id, graphics_str: graphics.clone() }),
            });
        }
    }
    fn change_team(&mut self, player: u32) {
        if !self.players.contains_key(&player) { return; }
        let mut game = self.control_match();
        let plan = game.request_change_team(GameState::Setup, &mut self.teams, &mut self.colors,
            &self.soldier_table, player, &mut ColorWords(&mut self.rng));
        let _ = plan;
        // Manager already changed all rows; emit its documented player/color/soldier order.
        self.broadcast(Event::TeamInfo(TeamInfoEvent { entity_id: i64::from(player), team: team_name(self.teams.get_team(player).unwrap()) }));
        let color = self.colors.color_of(player).unwrap();
        self.broadcast(Event::ColorInfo(ColorInfoEvent { entity_id: i64::from(player), color: GraphwarColor { r: color.r, g: color.g, b: color.b } }));
        let soldiers = self.players[&player].soldiers.clone();
        for id in soldiers { self.broadcast(Event::TeamInfo(TeamInfoEvent { entity_id: i64::from(id), team: team_name(self.teams.get_team(id).unwrap()) })); }
        self.colors.take_outbox();
    }
    fn remove_soldier(&mut self, id: u32) {
        self.teams.remove_from_team(id);
        self.positions.remove(&i64::from(id));
        self.bot_populations.remove(&i64::from(id));
        if let Some(game) = &mut self.game {
            game.handle_entity_removed(i64::from(id));
            game.soldiers.retain(|soldier| soldier.id != i64::from(id));
            game.teams.remove(&i64::from(id));
        }
        self.broadcast(Event::EntityRemoved(EntityRemovedEvent { entity_id: i64::from(id) }));
        self.broadcast(Event::RemoveTeam(RemoveTeamEvent { entity_id: i64::from(id) }));
    }
    fn rebuild_soldier_table(&mut self) {
        self.soldier_table = SoldierTable::new();
        for (&player, roster) in &self.players { for &soldier in &roster.soldiers { self.soldier_table.add_soldier(soldier, player); } }
    }
    fn remove_player(&mut self, id: u32) {
        let Some(player) = self.players.remove(&id) else { return };
        for soldier in player.soldiers { self.remove_soldier(soldier); }
        let removed_connection = self.ownership.handle_entity_removed_event(id);
        self.ownership.take_outbox();
        if let Some(removed) = removed_connection {
            if let Some(peer) = self.peers.get_mut(&removed.connection_id) {
                peer.queue(&frame(&Event::ConnectionRemoved(ConnectionRemovedEvent {
                    connection_id: i64::from(removed.connection_id), reason: None,
                })));
                peer.closing = true;
            }
        }
        self.teams.remove_from_team(id);
        self.colors.handle_entity_removed_event(id);
        self.colors.take_outbox();
        self.active.retain(|entry| entry.0 != id);
        self.fired.remove(&id);
        self.info.current_player_count = self.players.len() as i64;
        self.broadcast(Event::EntityRemoved(EntityRemovedEvent { entity_id: i64::from(id) }));
        self.broadcast(Event::RemoveTeam(RemoveTeamEvent { entity_id: i64::from(id) }));
        self.rebuild_soldier_table();
    }
    fn disconnect(&mut self, connection: u32) {
        let Some(mut peer) = self.peers.remove(&connection) else { return };
        // Original forward_specific addresses only this connection. A queued
        // refusal already carries its exact reason and must not be replaced.
        if !peer.closing {
            peer.queue(&frame(&Event::ConnectionRemoved(ConnectionRemovedEvent {
                connection_id: i64::from(connection), reason: None,
            })));
            let _ = peer.flush();
        }
        let _ = peer.stream.shutdown(Shutdown::Both);
        for player in self.ownership.players_of_connection(connection) { self.remove_player(player); }
        self.awaiting_ack.remove(&connection);
        if self.info.game_state == "SynchronizingResults" && self.awaiting_ack.is_empty() { self.execute_pending(); }
        if self.players.is_empty() && !self.campaign.as_ref().is_some_and(|campaign| campaign.ended) {
            self.return_setup();
            // Private host reentry is scaffold policy: an interrupted campaign
            // creates a fresh roster; a completed campaign keeps its result.
            if let Some(campaign) = &mut self.campaign {
                campaign.human = None;
                campaign.turns = 0;
                for target in self.target_manager.targets().collect::<Vec<_>>() { self.teams.remove_from_team(target); }
                self.target_manager = GraphwarTargetManager::new();
            }
        }
    }

    fn start_game(&mut self) -> io::Result<()> {
        let mut game = self.control_match();
        let soldiers: Vec<u32> = self.players.values().flat_map(|p| p.soldiers.iter().copied()).collect();
        let mut targets: Vec<u32> = self.target_manager.targets().collect();
        targets.sort_unstable();
        if !game.setup_and_start_game(&ManagerBytes::default(), &self.teams, &soldiers, &targets) { return Ok(()); }
        let ids: Vec<u32> = soldiers.iter().chain(&targets).copied().collect();
        self.cancel_workers();
        let generator = GraphwarLevelGenerator;
        let mut generated = None;
        for _ in 0..16 {
            let obstacles = if let Some(campaign) = &self.campaign {
                campaign_levels::generate_obstacles(campaign.level.index as usize, &mut || self.rng.next_u64()).unwrap()
            } else { generator.generate_terrain(&mut || self.rng.next_u64(), 0) };
            let mut table = crate::graphwar_obstacle_manager::ObstacleTable::new();
            for obstacle in &obstacles { table.add_obstacle(obstacle.x, obstacle.y, obstacle.r); }
            let queue = std::rc::Rc::new(std::cell::RefCell::new(crate::graphwar_event_queue::GraphwarEventQueue::new()));
            let positions = crate::graphwar_plane_pos_manager::GraphwarPlanePosManager::new(queue);
            let mut complete = true;
            for &id in &ids {
                if generator.place_entity(id, &self.teams, &positions.borrow(), &table, &mut || self.rng.next_u64())
                    || positions.borrow().get_position(id).is_none() { complete = false; break; }
            }
            if complete {
                let targets = ids.iter().map(|&id| {
                    let [x, y, radius] = positions.borrow().get_position(id).unwrap();
                    Target { id: i64::from(id), x, y, radius }
                }).collect::<Vec<_>>();
                generated = Some((obstacles, targets)); break;
            }
        }
        let Some((obstacles, targets)) = generated else {
            return Err(io::Error::other("could not place the roster on generated terrain"));
        };
        let circles: Vec<_> = obstacles.iter().map(|o| (o.x, o.y, o.r)).collect();
        self.positions = targets.iter().map(|p| (p.id, *p)).collect();
        let soldier_positions = targets.into_iter().filter(|target| !self.target_manager.contains(target.id as u32)).collect();
        game = Match::new(self.room(), circles.clone(), soldier_positions, (0, 0));
        for target in self.target_manager.targets() {
            game.register_target_position(self.positions[&i64::from(target)], Team::Two.id());
        }
        if let Some(campaign) = &self.campaign {
            game.configure_campaign(campaign.level.index as usize);
            if let Some(limit) = campaign.level.turn_limit {
                let events = game.set_turn_limit(i64::from(limit));
                self.kernel_messages(events);
            }
            let events = game.set_turn_count(0);
            self.kernel_messages(events);
        }
        for (&id, roster) in &self.players {
            let soldiers: Vec<i64> = roster.soldiers.iter().map(|&sid| i64::from(sid)).collect();
            game.register_player(i64::from(id), runtime_team(self.teams.get_team(id).unwrap()), &soldiers);
            for sid in soldiers { game.note_skin_graphics(sid, &roster.profile.skin); }
        }
        self.rotation = 0;
        self.life_commit_ticks.clear();
        self.bot_populations.clear();
        self.broadcast(Event::ClearObstacles(ClearObstaclesEvent {}));
        for (pos_x, pos_y, radius) in circles { self.broadcast(Event::AddObstacle(AddObstacleEvent { pos_x, pos_y, radius })); }
        let positions: Vec<Target> = self.positions.values().copied().collect();
        for position in positions {
            self.broadcast(Event::PosInfo(PosInfoEvent { entity_id: position.id, pos_x: position.x, pos_y: position.y, radius: position.radius }));
            self.broadcast(Event::LifeInfo(LifeInfoEvent { entity_id: position.id, alive: true }));
            if !self.target_manager.contains(position.id as u32) {
                self.broadcast(Event::FunctionInfo(FunctionInfoEvent { owner_id: position.id, function: String::new(), corrected_function: None }));
            }
        }
        self.game = Some(game);
        self.begin_round()
    }
    fn begin_round(&mut self) -> io::Result<()> {
        self.begin_round_at(self.tick())
    }
    fn begin_round_at(&mut self, tick: i64) -> io::Result<()> {
        let Some(mut game) = self.game.take() else { return Ok(()) };
        let players: Vec<u32> = self.players.keys().copied().collect();
        self.active.clear(); self.fired.clear(); self.round += 1;
        let now = self.now_ms();
        // Match's public turn methods take milliseconds. Anchor their tick_at
        // lookup to this exact dispatched tick instead of rounding tick -> ms -> tick.
        game.tick_base = (tick, now);
        let timer = self.info.time_mode.clone();
        if self.info.turn_mode == "SimultaneousTurns" {
            let order: Vec<i64> = players.iter().map(|&id| i64::from(id)).collect();
            let (messages, starts) = game.begin_simultaneous_turn(&order, now, &timer);
            for start in starts {
                if let Some((player, soldier)) = start.decision.broadcast().filter(|entry| entry.1 != 0) {
                    self.active.push((player as u32, soldier, start.decision.flip().unwrap()));
                }
            }
            self.kernel_messages(messages);
        } else {
            for _ in 0..players.len() {
                let player = players[self.rotation % players.len()]; self.rotation += 1;
                let start = game.begin_next_turn(i64::from(player), false, now, &timer);
                if let Some((player, soldier)) = start.decision.broadcast().filter(|entry| entry.1 != 0) {
                    self.active.push((player as u32, soldier, start.decision.flip().unwrap()));
                    self.kernel_messages(start.messages); break;
                }
            }
        }
        self.deadline = crate::graphwar_tick_handler::end_of_turn_tick(tick, &timer);
        self.game = Some(game);
        if self.active.is_empty() { self.end_game(); return Ok(()); }
        let bots: Vec<_> = self.active.iter().copied().filter(|(id, _, _)| self.players[id].bot.is_some()).collect();
        for (player, soldier, flip) in bots { self.spawn_bot(player, soldier, flip)?; }
        Ok(())
    }
    fn update_function(&mut self, player: u32, function: String) {
        let Some((_, soldier, _)) = self.active.iter().find(|entry| entry.0 == player).copied() else { return };
        if self.fired.contains(&player) { return; }
        self.broadcast(Event::FunctionInfo(FunctionInfoEvent { owner_id: soldier, function, corrected_function: None }));
    }
    fn fire_player(&mut self, player: u32) -> io::Result<()> {
        if let Some((_, soldier, _)) = self.active.iter().find(|entry| entry.0 == player).copied() {
            if self.fired.insert(player) {
                self.broadcast(Event::FunctionFire(FunctionFireEvent { soldier_id: soldier }));
            }
        }
        self.maybe_calculate()
    }
    fn maybe_calculate(&mut self) -> io::Result<()> {
        if self.info.game_state != "WaitingForFunctions" || self.active.is_empty()
            || !self.active.iter().all(|entry| self.fired.contains(&entry.0)) { return Ok(()); }
        let Some(game) = self.game.take() else { return Ok(()) };
        let shots: Vec<OwnedShot> = self.active.iter().filter_map(|&(_, soldier, flip)| {
            let position = game.soldiers.iter().find(|p| p.id == soldier)?;
            let text = self.function_info.get(&soldier).map(|info| info.function.clone()).unwrap_or_default();
            Some(OwnedShot { owner: soldier, text, x: position.x, y: position.y, flip })
        }).collect();
        self.state(GameState::CalculatingResults);
        let (sender, receiver) = mpsc::channel();
        let cancel = Arc::new(AtomicBool::new(false));
        let worker_cancel = cancel.clone();
        thread::Builder::new().name("graphwar-host-calculate".into()).stack_size(8 << 20).spawn(move || {
            if worker_cancel.load(Ordering::Relaxed) { return; }
            let submissions: Vec<_> = shots.iter().map(OwnedShot::submission).collect();
            let outcomes = game.fire_functions(&submissions);
            if !worker_cancel.load(Ordering::Relaxed) { let _ = sender.send(Calculation { game, shots, outcomes }); }
        })?;
        self.calculation = Some(CalculationWorker { receiver, cancel });
        Ok(())
    }
    fn poll_workers(&mut self) -> io::Result<()> {
        if let Some(worker) = &self.calculation {
            match worker.receiver.try_recv() {
                Ok(calculation) => {
                    self.calculation = None;
                    let mode = calculation.game.sampling_mode();
                    for shot in &calculation.shots {
                        self.broadcast(Event::FunctionInfo(FunctionInfoEvent { owner_id: shot.owner,
                            function: shot.text.clone(), corrected_function: Some(corrected_function_text_mode(mode, &shot.text, shot.x, shot.y, shot.flip)) }));
                    }
                    for (shot, outcome) in calculation.shots.iter().zip(&calculation.outcomes) {
                        self.broadcast(Event::FunctionPoints(FunctionPointsEvent { owner_id: shot.owner,
                            start_x: shot.x, start_y: shot.y, end_x: outcome.stop.0 }));
                    }
                    self.pending = Some(calculation);
                    self.awaiting_ack = self.peers.iter().filter(|(_, p)| p.gsm_admitted && !p.closing).map(|(&id, _)| id).collect();
                    self.sync_started = self.now_ms();
                    self.state(GameState::SynchronizingResults);
                    if self.awaiting_ack.is_empty() { self.execute_pending(); }
                }
                Err(mpsc::TryRecvError::Empty) => {}
                Err(mpsc::TryRecvError::Disconnected) => {
                    self.calculation = None; self.return_setup();
                    return Err(io::Error::other("host calculation worker stopped without a result"));
                }
            }
        }
        let mut completed = Vec::new();
        for (index, worker) in self.bot_workers.iter().enumerate() {
            match worker.receiver.try_recv() {
                Ok(result) => completed.push((index, Some(result))),
                Err(mpsc::TryRecvError::Disconnected) => completed.push((index, None)),
                Err(mpsc::TryRecvError::Empty) => {}
            }
        }
        for (index, result) in completed.into_iter().rev() {
            let worker = self.bot_workers.swap_remove(index);
            if let Some(result) = result {
                if worker.round == self.round && self.info.game_state == "WaitingForFunctions"
                    && self.active.iter().any(|entry| entry.0 == worker.player && entry.1 == worker.soldier)
                {
                    self.bot_populations.insert(worker.soldier, result.survivors);
                    self.update_function(worker.player, result.text);
                    self.fire_player(worker.player)?;
                }
            }
        }
        Ok(())
    }
    fn execute_pending(&mut self) {
        let Some(mut calculation) = self.pending.take() else { return };
        let tick = self.tick();
        // A peer may leave while geometry runs or while other peers calculate.
        // Reconcile owned runtime geometry before committing the batch.
        calculation.game.soldiers.retain(|soldier| self.positions.contains_key(&soldier.id));
        for outcome in &mut calculation.outcomes {
            outcome.killed.retain(|id| self.positions.contains_key(id));
            outcome.hits.retain(|hit| self.positions.contains_key(&hit.id));
        }
        let shots: Vec<_> = calculation.shots.iter().map(OwnedShot::submission).collect();
        let messages = calculation.game.execute_results(&shots, &calculation.outcomes, tick);
        // execute_results is invoked only after the real connection ACK barrier. Its
        // previously published calculation prefix must not be sent a second time.
        let suffix: Vec<String> = messages.into_iter().skip_while(|message| {
            !matches!(serde_json::from_str::<Event>(message), Ok(Event::GameStateInfo(ref state)) if state.game_state == "SynchronizingResults")
        }).skip(1).collect();
        self.kernel_messages(suffix);
        // execute_results only queues future Life/obstacle side effects. Their
        // original exact-tick commits arrive through Match::handle_tick below.
        self.execution_until = Some(crate::game::execution_end_tick(tick as u32, &calculation.outcomes));
        self.game = Some(calculation.game);
    }
    fn advance(&mut self) -> io::Result<()> {
        let current = self.tick();
        while self.last_dispatched_tick < current {
            self.last_dispatched_tick += 1;
            self.advance_tick(self.last_dispatched_tick)?;
        }
        Ok(())
    }
    fn advance_tick(&mut self, tick: i64) -> io::Result<()> {
        let wire_tick = tick as u32;
        if let Some(game) = &mut self.game {
            let messages = game.handle_tick(i64::from(wire_tick));
            for message in messages {
                let event: Event = serde_json::from_str(&message).expect("Match emits official JSON");
                let death = match event {
                    Event::LifeInfo(life) if !life.alive => Some(life.entity_id),
                    _ => None,
                };
                self.kernel_messages(vec![message]);
                // Observe the actual tick-produced commit only after it enters
                // the output path. Never copy LifeQueuedDeath's advertised tick.
                if let Some(entity) = death { self.life_commit_ticks.insert(entity, wire_tick); }
            }
        }
        if self.info.game_state == "WaitingForFunctions" {
            if self.game.as_ref().is_some_and(|game| game.ending().is_some()) {
                self.end_game_at(tick);
            } else if self.active.is_empty() {
                self.begin_round_at(tick)?;
            }
            if self.info.game_state == "WaitingForFunctions" && self.deadline.is_some_and(|end| tick >= end) {
                for (player, soldier, _) in self.active.clone() {
                    if self.fired.insert(player) { self.broadcast(Event::FunctionFire(FunctionFireEvent { soldier_id: soldier })); }
                }
            }
            self.maybe_calculate()?;
        }
        if self.info.game_state == "SynchronizingResults" && self.now_ms() - self.sync_started >= ACK_TIMEOUT_MS {
            for connection in self.awaiting_ack.clone() { self.disconnect(connection); }
        }
        // GSM uses an exact u32 tick bucket. An unsigned >= comparison would
        // finish early when the original wrapping deadline lies after rollover.
        if self.info.game_state == "ExecutingResults" && self.execution_until == Some(wire_tick) {
            self.execution_until = None;
            if let Some(game) = &mut self.game {
                let messages = game.end_turn();
                let ended = game.ending().is_some();
                self.kernel_messages(messages);
                if ended { self.end_game_at(tick); } else { self.begin_round_at(tick)?; }
            }
        }
        if self.info.game_state == "EndingGame" && self.ending_until.is_some_and(|end| tick >= end) { self.return_setup(); }
        Ok(())
    }
    fn end_game(&mut self) {
        self.end_game_at(self.tick());
    }
    fn end_game_at(&mut self, tick: i64) {
        if self.info.game_state != "EndingGame" { self.state(GameState::EndingGame); }
        if let Some(campaign) = &mut self.campaign {
            let winner = self.game.as_ref().map(|game| {
                let (team1, team2) = game.get_alive_teams();
                crate::turnstate::winner_byte(team1, team2, game.turn_limit.is_some())
            });
            campaign.ended = true;
            campaign.winner = winner;
            campaign.completed = winner == Some(0);
            // Campaign results remain available for recording/completion until
            // the owner explicitly closes or starts another private authority.
            self.ending_until = None;
        } else { self.ending_until = Some(tick + 120); }
        self.cancel_workers();
    }
    fn return_setup(&mut self) {
        self.cancel_workers(); self.pending = None; self.game = None;
        self.active.clear(); self.fired.clear(); self.positions.clear();
        self.awaiting_ack.clear(); self.execution_until = None; self.ending_until = None; self.deadline = None;
        self.function_info.clear(); self.function_points.clear(); self.function_active.clear(); self.alive.clear();
        self.life_commit_ticks.clear();
        self.state(GameState::Setup);
        self.broadcast(Event::ClearObstacles(ClearObstaclesEvent {}));
        for player in self.players.keys().copied().collect::<Vec<_>>() {
            for event in self.player_events(player) { self.broadcast(event); }
        }
    }

    fn spawn_bot(&mut self, player: u32, soldier: i64, flip: bool) -> io::Result<()> {
        let game = self.game.as_ref().unwrap();
        let Some(position) = game.soldiers.iter().find(|p| p.id == soldier).copied() else { return Ok(()) };
        let sampling_mode = game.sampling_mode();
        let mask = game.obstacle_mask().to_vec();
        let targets: Vec<Target> = game.collision_targets().into_iter().filter(|target| target.id != soldier).collect();
        let teams: Vec<(i64, u8)> = game.teams.iter().map(|(&id, &team)| (id, team.saturating_sub(1))).collect();
        let level = self.players[&player].bot.unwrap();
        let mode = if self.modes.function_mode == FunctionMode::DiffEqFunction { VarMode::DiffEq } else { VarMode::Normal };
        let budget = self.config.bot_budget_secs;
        let mut seed = [0u8; 32];
        for part in seed.chunks_exact_mut(8) { part.copy_from_slice(&self.rng.next_u64().to_le_bytes()); }
        let previous = self.bot_populations.remove(&soldier);
        let (sender, receiver) = mpsc::channel();
        let cancel = Arc::new(AtomicBool::new(false)); let stop = cancel.clone();
        thread::Builder::new().name("graphwar-host-bot".into()).stack_size(8 << 20).spawn(move || {
            let params = ai::difficulty_params(level);
            let context = ScoringContext { x0: position.x, y0: position.y, flip, step: crate::SERVER_STEP,
                sampling_mode, mask: &mask, targets: &targets, limit: params.limit, shooter_id: soldier, teams: &teams };
            let evolver = SoldierEvolver::new(params, mode, context);
            let mut rng = ChaCha12::from_seed(&seed); let mut next = || rng.next_u64();
            let mut population = previous.unwrap_or_else(|| evolver.seed_population(&mut next));
            // Same existing evolution primitives, with cooperative stop checks added
            // at score/generation boundaries. An in-progress geometry call completes.
            let mut score = |tokens: &[crate::Token], phase| {
                if stop.load(Ordering::Relaxed) {
                    ai::Evaluation { score: -f64::MAX, dist: ai::DIST_SENTINEL, hits: 0, esi: 0 }
                } else { evolver.ctx.evaluate(tokens, phase) }
            };
            for individual in &mut population {
                if stop.load(Ordering::Relaxed) { return; }
                if individual.score == 0.0 { individual.set_evaluation(score(&individual.tokens, ai::Phase::Coarse)); }
            }
            let start = Instant::now(); let mut words = ai::Words::new(&mut next);
            for _ in 0..evolver.params.generations {
                if stop.load(Ordering::Relaxed) || start.elapsed().as_secs_f64() > budget { break; }
                population = ai::next_generation_w(&population, &evolver.params, mode, &mut words, &mut score);
            }
            if !stop.load(Ordering::Relaxed) {
                let tokens = population.first().map(|p| p.tokens.as_slice()).unwrap_or(&[]);
                let _ = sender.send(BotResult { text: crate::math_function::to_text(tokens), survivors: population });
            }
        })?;
        self.bot_workers.push(BotWorker { player, soldier, round: self.round, receiver, cancel });
        Ok(())
    }
}
impl Drop for HostServer { fn drop(&mut self) { self.stop(); } }

fn graphics_events(entity: u32, profile: &LocalPlayerProfile) -> Vec<Event> {
    let entity_id = i64::from(entity);
    vec![Event::SkinGraphicsInfo(SkinGraphicsInfoEvent { entity_id, graphics_str: profile.skin.clone() }),
         Event::FaceGraphicsInfo(FaceGraphicsInfoEvent { entity_id, graphics_str: profile.face.clone() }),
         Event::HatGraphicsInfo(HatGraphicsInfoEvent { entity_id, graphics_str: profile.hat.clone() })]
}
