//! Core game client module container, outbound request methods, 60 Hz catch-up loop,
//! and unified `LiveGameClient` runtime across campaign, multiplayer, and replay modes.

use std::cell::RefCell;
use std::rc::Rc;

use crate::events::Event;
use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_client_connection_handler::{GraphwarClientConnectionHandler, Transport};
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_recorder::GraphwarGameRecorder;
use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_config::GraphwarPlayerConfig;
use crate::graphwar_tick_handler::GraphwarTickHandler;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_game_client::*;

/// Command key forwarded from the UI button bus to request starting the match.
pub const CMD_START_GAME: &str = "start_game";
/// Command key forwarded from the UI button bus to fire the current function.
pub const CMD_FIRE: &str = "fire";

/// Classified action for a forwarded button command name.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CommandAction {
    /// Push `Event` onto the outbound client event queue.
    Queue(Event),
    /// Delegate to [`GraphwarGameClient::fire_function`].
    FireRequest,
    /// Ignore unrecognized button command names.
    Ignored,
}

/// Classify a UI command string via [`GraphwarBackend::classify_button`].
pub fn on_command(name: &str) -> CommandAction {
    GraphwarBackend::classify_button(name)
}

impl GraphwarGameClient {
    /// Queue a `GameStartRequest` event.
    pub fn request_start_game(&mut self) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::GameStartRequest(ge::GameStartRequestEvent {}),
        );
    }

    /// Queue a `ChangeTeamRequest` for `player_id`.
    pub fn request_change_team(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id }),
        );
    }

    /// Queue a `RemovePlayerRequest` for `player_id`.
    pub fn request_remove_player(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id }),
        );
    }

    /// Queue an `AddSoldierRequest` for `player_id`.
    pub fn request_add_soldier(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id }),
        );
    }

    /// Queue a `RemoveSoldierRequest` for `player_id`.
    pub fn request_remove_soldier(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::RemoveSoldierRequest(ge::RemoveSoldierRequestEvent { player_id }),
        );
    }

    /// Queue an `AxisModeChangeRequest`.
    pub fn request_axis_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {}),
        );
    }

    /// Queue a `FunctionModeChangeRequest`.
    pub fn request_function_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {}),
        );
    }

    /// Queue a `TurnModeChangeRequest`.
    pub fn request_turn_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {}),
        );
    }

    /// Queue a `TimeModeChangeRequest`.
    pub fn request_time_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {}),
        );
    }
}

/// UI command keys `add_bot_0`..`add_bot_5` and their corresponding bot difficulty level values.
pub const ADD_BOT_KEYS: &[(&str, u32)] = &[
    ("add_bot_0", 3),
    ("add_bot_1", 10),
    ("add_bot_2", 25),
    ("add_bot_3", 100),
    ("add_bot_4", 250),
    ("add_bot_5", 1000),
];

/// Map an `add_bot_N` command key to its bot difficulty level, or `None` if unrecognized.
pub fn add_bot_value(key: &str) -> Option<u32> {
    ADD_BOT_KEYS.iter().find(|(k, _)| *k == key).map(|(_, v)| *v)
}

/// Iteration counters observed during a single [`GraphwarGameClient::process`] call.
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct FrameTicks {
    /// Number of `should_tick` probes (`1 + ticks`).
    pub probes: u32,
    /// Number of [`GraphwarGameClient::tick`] steps executed.
    pub ticks: u32,
    /// Number of event-handler pumps executed (equal to `ticks`).
    pub pumps: u32,
}

/// Standard panic message when `Option::unwrap` fails on `None`.
pub const MSG_OPTION_UNWRAP: &str = "called `Option::unwrap()` on a `None` value";

/// Panic message when `RefCell::try_borrow_mut` detects an active borrow.
pub const MSG_ALREADY_MUTABLY_BORROWED: &str = "already mutably borrowed";

/// Core game client owning the shared event queue, event handler, and 22-manager module container.
#[repr(C)]
pub struct GraphwarGameClient {
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub event_handler: GraphwarEventHandler,
    pub modules: Rc<RefCell<GraphwarModuleContainer>>,
}

impl GraphwarGameClient {
    /// Construct a game client wired with all 22 client modules; pass `addr: None` for offline replay sessions.
    pub fn new(
        addr: Option<std::net::SocketAddr>,
        config: Option<Rc<RefCell<GraphwarPlayerConfig>>>,
    ) -> Self {
        Self::with_transport::<std::net::TcpStream>(addr, config, None)
    }

    /// Construct a game client over a generic [`Transport`] with an optional campaign rank override.
    pub fn with_transport<S: Transport + Send + 'static>(
        addr: Option<std::net::SocketAddr>,
        config: Option<Rc<RefCell<GraphwarPlayerConfig>>>,
        level_override: Option<Box<dyn Fn() -> Option<u32>>>,
    ) -> Self {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(Rc::clone(&queue));
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        modules
            .borrow_mut()
            .add_module(GraphwarTickHandler::new(&mut handler, queue.clone()));
        let endpoint = addr.unwrap_or_else(|| (std::net::Ipv6Addr::LOCALHOST, 0).into());
        let connection = GraphwarClientConnectionHandler::<S>::new(
            &mut handler, queue.clone(), Rc::downgrade(&modules), endpoint,
        );
        modules.borrow_mut().add_module(connection);
        let container = Rc::downgrade(&modules);
        let local = match level_override {
            None => GraphwarLocalPlayerManager::new(&mut handler, queue.clone(), container, config),
            Some(read) => GraphwarLocalPlayerManager::with_level_override(
                &mut handler, queue.clone(), container, config, Some(read),
            ),
        };
        modules.borrow_mut().add_module(local);
        register_game_modules(&modules, &mut handler, &queue, addr.is_some(), true, false);
        Self {
            event_queue: queue,
            event_handler: handler,
            modules,
        }
    }

    /// Construct and install a [`GraphwarGameRecorder`] module for live match recording.
    pub fn start_game_recorder(&mut self) {
        let mut modules = self.modules.borrow_mut();
        modules.add_module(GraphwarGameRecorder::new(
            &mut self.event_handler,
            self.event_queue.clone(),
            Rc::downgrade(&self.modules),
        ));
    }

    /// Start the asynchronous TCP connection via [`GraphwarClientConnectionHandler::connect`].
    pub fn connect(&self) {
        let handler = self.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>();
        handler
            .try_borrow_mut()
            .expect(MSG_ALREADY_MUTABLY_BORROWED)
            .connect();
    }

    /// Dispatch a single inbound server [`GraphwarEvent`] into the client managers without pumping the queue.
    pub fn inject_event(&self, event: GraphwarEvent) {
        crate::graphwar_remote_event_handler::GraphwarRemoteEventHandler::handle_server_remote_event(
            event,
            &self.event_queue,
            &Rc::downgrade(&self.modules),
        );
    }

    /// Drain and dispatch all pending events in the client event queue.
    pub fn process_events(&mut self) {
        self.event_handler.process_events();
    }

    /// Subscribe `callback` to `name` on the client's [`GraphwarEventHandler`].
    pub fn subscribe_to_event(
        &mut self,
        name: &str,
        callback: Box<dyn FnMut(&GraphwarEvent)>,
    ) {
        self.event_handler.subscribe_to_event(name, callback);
    }

    /// Poll `process` with a 1 ms `sleep` interval until at least one player is registered
    /// under the local connection's `connection_id`, or until `process` returns `false`.
    pub fn wait_for_players<S: Transport + Send + 'static>(
        &mut self,
        mut process: impl FnMut(&mut Self) -> bool,
        mut sleep: impl FnMut(std::time::Duration),
    ) -> bool {
        use crate::graphwar_player_manager::GraphwarPlayerManager;

        loop {
            let connection = self.get_module::<GraphwarClientConnectionHandler<S>>();
            {
                let handler = connection.borrow_mut();
                if let Some(connection_id) = handler.connection_id {
                    let players = self.get_module::<GraphwarPlayerManager>();
                    if !players
                        .borrow_mut()
                        .get_players_from_connection(connection_id)
                        .is_empty()
                    {
                        return true;
                    }
                }
            }
            if !process(self) {
                return false;
            }
            sleep(std::time::Duration::from_millis(1));
        }
    }

    /// Shared 60 Hz catch-up loop invoking `pump` immediately after each due tick.
    pub(crate) fn process_with(&mut self, mut pump: impl FnMut(&mut Self)) -> FrameTicks {
        let tick = self.get_module::<GraphwarTickHandler>();
        let mut frame = FrameTicks::default();
        loop {
            frame.probes += 1;
            if !tick.borrow_mut().should_tick() {
                return frame;
            }
            self.tick();
            frame.ticks += 1;
            pump(self);
            frame.pumps += 1;
        }
    }
}

/// Register the shared set of game state managers into `modules` in initialization order.
pub(crate) fn register_game_modules(
    modules: &Rc<RefCell<GraphwarModuleContainer>>,
    handler: &mut GraphwarEventHandler,
    queue: &Rc<RefCell<GraphwarEventQueue>>,
    enable_bot_workers: bool,
    record_history: bool,
    is_server: bool,
) {
    use crate::function_history_recorder::FunctionHistoryRecorder;
    use crate::game::GraphwarGameStateManager;
    use crate::graphwar_color_manager::GraphwarColorManager;
    use crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
    use crate::graphwar_effect_manager::GraphwarEffectManager;
    use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
    use crate::graphwar_life_manager::GraphwarLifeManager;
    use crate::graphwar_mode_manager::GraphwarModeManager;
    use crate::graphwar_name_manager::GraphwarNameManager;
    use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
    use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use crate::graphwar_player_manager::GraphwarPlayerManager;
    use crate::graphwar_rank_manager::GraphwarRankManager;
    use crate::graphwar_soldier_manager::SoldierTable;
    use crate::graphwar_target_manager::GraphwarTargetManager;
    use crate::graphwar_team_manager::GraphwarTeamManager;
    use crate::graphwar_turn_manager::GraphwarTurnManager;

    let weak = Rc::downgrade(modules);
    macro_rules! add {
        ($manager:expr) => {
            modules.borrow_mut().add_module($manager)
        };
    }

    add!(GraphwarPlayerManager::new(
        handler,
        queue.clone(),
        weak.clone()
    ));
    add!(SoldierTable::new(handler, queue.clone(), weak.clone()));
    add!(GraphwarPlanePosManager::new(handler, queue.clone()));
    add!(GraphwarGameStateManager::new(
        handler,
        queue.clone(),
        weak.clone(),
        is_server
    ));
    add!(GraphwarFunctionManager::new(queue.clone(), weak.clone()));
    add!(GraphwarTargetManager::new(handler, queue.clone(), weak.clone()));
    add!(GraphwarTeamManager::new(handler, queue.clone(), weak.clone()));
    add!(GraphwarLifeManager::new(handler, queue.clone()));
    add!(GraphwarObstacleManager::new(handler, queue.clone(), weak.clone()));
    add!(GraphwarTurnManager::new(handler, queue.clone(), weak.clone()));
    add!(GraphwarEffectManager::new(handler, queue.clone(), weak.clone()));
    add!(GraphwarModeManager::new(handler, queue.clone(), weak.clone()));
    add!(GraphwarGraphicsManager::new(handler, queue.clone(), weak.clone()));
    add!(GraphwarEntityEffectManager::new(handler, queue.clone(), weak.clone()));
    add!(if enable_bot_workers {
        GraphwarComputerPlayerManager::new(handler, queue.clone(), weak.clone())
    } else {
        GraphwarComputerPlayerManager::with_worker(handler, queue.clone(), weak.clone(), None)
    });
    if record_history {
        add!(FunctionHistoryRecorder::new(handler, queue.clone(), weak.clone()));
    }
    add!(GraphwarNameManager::new(handler, queue.clone(), weak.clone()));
    add!(GraphwarColorManager::new(handler, queue.clone(), weak.clone()));
    add!(GraphwarRankManager::new(handler, queue.clone(), weak.clone()));
}

impl GraphwarGameClient {
    /// Query the current TCP [`ConnectionState`](crate::graphwar_client_connection_handler::ConnectionState).
    pub fn get_connection_state(&self) -> crate::graphwar_client_connection_handler::ConnectionState {
        self.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>()
            .borrow()
            .get_connection_state()
    }

    /// Close the active TCP connection via [`GraphwarClientConnectionHandler::disconnect`].
    pub fn disconnect(&self) {
        let handler = self.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>();
        handler
            .try_borrow_mut()
            .expect(MSG_ALREADY_MUTABLY_BORROWED)
            .disconnect();
    }

    /// Run the 60 Hz fixed-step catch-up loop, ticking and pumping events while ticks are due.
    pub fn process(&mut self) -> FrameTicks {
        self.process_with(Self::process_events)
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_client__conn_facade_tests.rs"]
mod conn_facade_tests;

/// Saturating nanosecond difference `later - earlier` between two `(secs, nanos)` timestamps.
pub fn nanos_between(later: (u64, u32), earlier: (u64, u32)) -> u64 {
    let l = later.0 as u128 * 1_000_000_000 + later.1 as u128;
    let e = earlier.0 as u128 * 1_000_000_000 + earlier.1 as u128;
    l.saturating_sub(e).min(u64::MAX as u128) as u64
}

/// Add `d` nanoseconds to a `(secs, nanos)` timestamp with normalized carry.
pub fn add_nanos(base: (u64, u32), d: u64) -> (u64, u32) {
    let t = base.0 as u128 * 1_000_000_000 + base.1 as u128 + d as u128;
    ((t / 1_000_000_000) as u64, (t % 1_000_000_000) as u32)
}

impl GraphwarGameClient {
    /// Look up a registered manager `M` and return its cloned `Rc<RefCell<M>>` after releasing the container borrow.
    pub fn get_module<M: 'static>(&self) -> Rc<RefCell<M>> {
        self.modules.borrow().get_module::<M>().unwrap()
    }

    /// Advance [`GraphwarTickHandler`] by one 60 Hz step after releasing the container borrow.
    pub fn tick(&self) {
        let tick = self.get_module::<GraphwarTickHandler>();
        tick.borrow_mut().tick();
    }

    /// Send [`Self::update_function`] followed by a `FunctionFireRequest` for the first active local human player.
    pub fn fire_function(&mut self, function: &str) -> bool {
        use crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
        use crate::graphwar_turn_manager::GraphwarTurnManager;
        self.update_function(function);
        let turns = self.get_module::<GraphwarTurnManager>();
        let local = self.get_module::<GraphwarLocalPlayerManager>();
        let bots = self.get_module::<GraphwarComputerPlayerManager>();
        let players = turns.borrow().get_current_turn_players();
        for player_id in players {
            if !local.borrow().is_local_player(player_id) || bots.borrow().is_computer_player(player_id) {
                continue;
            }
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::FunctionFireRequest(
                    ge::FunctionFireRequestEvent { player_id },
                ));
            return true;
        }
        false
    }

    /// Queue a `FunctionUpdateRequest` for the first current-turn player that is local and not a bot.
    pub fn update_function(&mut self, function: &str) -> bool {
        use crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
        use crate::graphwar_turn_manager::GraphwarTurnManager;
        let turns = self.get_module::<GraphwarTurnManager>();
        let local = self.get_module::<GraphwarLocalPlayerManager>();
        let bots = self.get_module::<GraphwarComputerPlayerManager>();
        let players = turns.borrow().get_current_turn_players();
        for player_id in players {
            if !local.borrow().is_local_player(player_id) || bots.borrow().is_computer_player(player_id) {
                continue;
            }
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::FunctionUpdateRequest(
                    ge::FunctionUpdateRequestEvent {
                        player_id,
                        function: function.to_owned(),
                    },
                ));
            return true;
        }
        false
    }

    /// Queue a `NewBotRequest` with `level` if the client connection has an assigned `connection_id`.
    pub fn request_add_bot(&mut self, level: u32) -> bool {
        let handler = self.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>();
        let handler = handler.borrow_mut();
        let Some(connection_id) = handler.connection_id else { return false };
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::NewBotRequest(ge::NewBotRequestEvent {
                connection_id,
                level,
            }),
        );
        true
    }

    /// Queue a `ChatMessageRequest` tagged with the local `connection_id` if connected.
    pub fn send_chat_message(&mut self, message: String) -> bool {
        let handler = self.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>();
        let handler = handler.borrow_mut();
        let Some(connection_id) = handler.connection_id else { return false };
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::ChatMessageRequest(ge::ChatMessageRequestEvent {
                entity_id: connection_id,
                message,
            }),
        );
        true
    }

    /// Queue a `LockRequest` toggling the current room lock state in `GraphwarGameStateManager`.
    pub fn request_lock_change(&mut self) {
        use crate::graphwar_game_state_manager::GraphwarGameStateManager;
        let state = self.get_module::<GraphwarGameStateManager>();
        let state = state.borrow_mut();
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::LockRequest(ge::LockRequestEvent { lock: !state.lock }),
        );
    }

    /// Queue a `GameNameRequest` to change the room name.
    pub fn request_game_name_change(&mut self, game_name: &str) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent {
                game_name: game_name.to_owned(),
            }),
        );
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_client__f3_landing_tests.rs"]
mod f3_landing_tests;

/// Unified 60 Hz live client runtime driving campaign, LAN/online multiplayer, and replay sessions.
pub mod live_runtime {
    use super::{
        GraphwarEventQueue, GraphwarGameClient, GraphwarModuleContainer, GraphwarPlayerConfig,
    };
    use std::cell::RefCell;
    use std::collections::{BTreeMap, HashMap};
    use std::net::{SocketAddr, TcpStream};
    use std::rc::{Rc, Weak};

    use crate::events::Event;
    use crate::game::GraphwarGameStateManager;
    use crate::graphwar_backend::GraphwarBackend;
    use crate::graphwar_client_connection_handler::{
        ConnectionState, GraphwarClientConnectionHandler,
    };
    use crate::graphwar_color_manager::{GraphwarColor, GraphwarColorManager};
    use crate::graphwar_computer_player_manager::ComputerPlayers;
    use crate::graphwar_effect_manager::EffectType;
    use crate::graphwar_event::{self as ge, GraphwarEvent};
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_game_recorder::EventInfo;
    use crate::graphwar_game_state_manager::{
        GraphwarGameResult, GraphwarGameState as GameState,
    };
    use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
    use crate::graphwar_life_manager::LifeState;
    use crate::graphwar_local_player_manager::{
        GraphwarLocalPlayerManager, LocalPlayerProfile,
    };
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
    use crate::graphwar_name_manager::GraphwarNameManager;
    use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use crate::graphwar_player_manager::GraphwarPlayerManager;
    use crate::graphwar_rank_manager::GraphwarRankManager;
    use crate::graphwar_replay_player::{GraphwarReplayPlayer, ReplayInjectTarget};
    use crate::graphwar_soldier_manager::SoldierTable;
    use crate::graphwar_target_manager::GraphwarTargetManager;
    use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
    use crate::graphwar_tick_handler::{GraphwarTickHandler, NANOS_PER_SECOND};
    use crate::graphwar_turn_manager::{TurnManager, TurnMode};

    #[derive(Debug, Clone, PartialEq, Eq)]
    pub enum LiveClientMode {
        Campaign { level_key: String },
        MultiplayerHost,
        MultiplayerJoin,
        Replay,
    }

    #[cfg(not(feature = "player-build"))]
    use crate::_scaffold::plane_events::PlaneEvents;
    #[cfg(not(feature = "player-build"))]
    use crate::_scaffold::receive_probe::ReceiveProbe;

    #[derive(Debug, Clone, PartialEq)]
    pub struct LiveEffectSpawn {
        pub effect_id: u32,
        pub pos_x: f64,
        pub pos_y: f64,
        pub effect_type: EffectType,
        pub start_tick: u32,
    }

    #[derive(Debug, Clone)]
    pub struct LiveEntityRecord {
        pub entity_id: u32,
        pub owner_player_id: Option<u32>,
        pub is_target: bool,
        pub team: u8,
        pub pos_x: f64,
        pub pos_y: f64,
        pub radius: f64,
        pub alive: bool,
        pub dead_since_tick: Option<u32>,
        pub name: String,
        pub skin: String,
        pub face: String,
        pub hat: String,
        pub color: GraphwarColor,
    }

    #[derive(Debug, Clone)]
    pub struct LivePlayerRecord {
        pub player_id: u32,
        pub connection_id: u32,
        pub is_bot: bool,
        pub bot_tier: i32,
        // Team, name, and cosmetics may arrive in separate frames after PlayerInfo.
        pub team: Option<GraphwarTeam>,
        pub soldiers: u8,
        pub name: Option<String>,
        pub skin: Option<String>,
        pub face: Option<String>,
        pub hat: Option<String>,
        pub color: Option<GraphwarColor>,
        pub rank: Option<u32>,
    }

    /// Lightweight summary of inbound events observed during a frame.
    #[derive(Default)]
    #[allow(dead_code)]
    pub(crate) struct ReceiveSummary {
        tags: Vec<Event>,
        expression: Option<String>,
        corrected: Option<String>,
        soldier: Option<u32>,
        points: Option<(u32, f64, f64, f64)>,
    }

    #[cfg(not(feature = "player-build"))]
    impl ReceiveSummary {
        pub(crate) fn observe(&mut self, event: &GraphwarEvent) {
            self.tags.push(event.event());
            match event {
                GraphwarEvent::FunctionInfo(info) => {
                    if !info.function.is_empty() || info.corrected_function.is_some() {
                        self.expression = Some(info.function.clone());
                        self.soldier = Some(info.owner_id);
                        if let Some(corrected) = &info.corrected_function {
                            self.corrected = Some(corrected.clone());
                        }
                    }
                }
                GraphwarEvent::FunctionPoints(info) => {
                    self.points = Some((info.owner_id, info.start_x, info.start_y, info.end_x));
                }
                GraphwarEvent::FunctionFire(info) => {
                    self.soldier = Some(info.soldier_id);
                }
                _ => {}
            }
        }
    }

    #[cfg(not(feature = "player-build"))]
    pub(crate) fn flush_receive_summary(
        received: &mut ReceiveSummary,
        diag: &mut crate::_scaffold::live_client_diagnostics::LiveClientDiagnostics,
        from_network: bool,
    ) {
        if from_network {
            diag.frames_received = diag
                .frames_received
                .wrapping_add(received.tags.len() as u64);
        }
        for tag in received.tags.drain(..) {
            diag.state_sync_seen.insert(tag.wire_tag());
            *diag.event_counts.entry(format!("{tag:?}")).or_insert(0) += 1;
        }
        if let Some(expression) = received.expression.take() {
            diag.last_fired_expression = expression;
        }
        if let Some(corrected) = received.corrected.take() {
            diag.last_corrected_function = corrected;
        }
        if let Some(soldier) = received.soldier.take() {
            diag.last_fired_soldier = Some(soldier);
        }
        if let Some(points) = received.points.take() {
            diag.last_function_points = Some(points);
        }
    }

    #[cfg(not(feature = "player-build"))]
    pub(crate) fn observe_dispatched_event(
        core: &GraphwarGameClient,
        entry: &GraphwarEvent,
        is_replay: bool,
        diag: &mut crate::_scaffold::live_client_diagnostics::LiveClientDiagnostics,
    ) {
        match entry {
            GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id, alive }) => {
                if *alive {
                    diag.dead_since_tick.remove(entity_id);
                } else {
                    let tick = core
                        .get_module::<LifeState>()
                        .borrow()
                        .get_death_tick(*entity_id)
                        .unwrap_or_else(|| {
                            core.get_module::<GraphwarTickHandler>()
                                .borrow()
                                .current_tick()
                        });
                    diag.dead_since_tick.entry(*entity_id).or_insert(tick);
                }
            }
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => {
                diag.dead_since_tick.remove(entity_id);
            }
            GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}) => {
                diag.current_obstacles.clear();
            }
            GraphwarEvent::AddObstacle(ge::AddObstacleEvent {
                pos_x,
                pos_y,
                radius,
            }) => {
                diag.current_obstacles.push((*pos_x, *pos_y, *radius));
            }
            GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
                effect_id,
                pos_x,
                pos_y,
                effect_type,
                start_tick,
            }) => {
                *diag
                    .effect_spawn_counts
                    .entry(effect_type.name().to_owned())
                    .or_insert(0) += 1;
                diag.last_effect_pos = Some((*pos_x, *pos_y));
                diag.pending_effect_spawns.push(LiveEffectSpawn {
                    effect_id: *effect_id,
                    pos_x: *pos_x,
                    pos_y: *pos_y,
                    effect_type: *effect_type,
                    start_tick: *start_tick,
                });
            }
            GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id, message }) => {
                diag.pending_chat_messages.push((*entity_id, message.clone()));
            }
            event if !is_replay && event.is_client_request() => {
                diag.frames_sent = diag.frames_sent.wrapping_add(1);
            }
            _ => {}
        }
    }

    #[cfg(not(feature = "player-build"))]
    pub(crate) fn state_sync_progress_from_diag(
        diag: &crate::_scaffold::live_client_diagnostics::LiveClientDiagnostics,
    ) -> usize {
        const SYNC_EVENTS: [Event; 7] = [
            Event::NewConnection,
            Event::TurnModeInfo,
            Event::GameStateInfo,
            Event::GameNameInfo,
            Event::AxisModeInfo,
            Event::FunctionModeInfo,
            Event::TimeModeInfo,
        ];
        SYNC_EVENTS
            .iter()
            .filter(|ev| diag.state_sync_seen.contains(&ev.wire_tag()))
            .count()
    }

    #[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
    pub(crate) fn fractional_tick_from(core: &GraphwarGameClient) -> f64 {
        let th = core.get_module::<GraphwarTickHandler>();
        let guard = th.borrow();
        let elapsed = guard.now().saturating_duration_since(guard.base);
        let rem = elapsed.saturating_sub(guard.elapsed);
        f64::from(guard.current_tick)
            + rem.as_secs_f64() / crate::graphwar_tick_handler::tick_seconds()
    }

    #[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
    pub(crate) fn active_local_human_turn_from(
        core: &GraphwarGameClient,
        is_replay: bool,
    ) -> Option<(u32, u32)> {
        let state = core
            .get_module::<GraphwarGameStateManager>()
            .borrow()
            .game_state();
        if is_replay || state != GameState::WaitingForFunctions {
            return None;
        }
        let turns = core.get_module::<TurnManager>();
        let soldiers = core.get_module::<SoldierTable>();
        let bots = core.get_module::<ComputerPlayers>();
        let life = core.get_module::<LifeState>();
        let local = core.get_module::<GraphwarLocalPlayerManager>();
        let cur_soldiers = turns.borrow().get_current_turn_soldiers();
        let sm = soldiers.borrow();
        let bm = bots.borrow();
        let lm = life.borrow();
        let lpm = local.borrow();
        for sid in cur_soldiers {
            if lm.get_alive(sid) != Some(true) {
                continue;
            }
            let Some(owner) = sm.get_soldier_owner(sid) else {
                continue;
            };
            if bm.is_computer_player(owner) {
                continue;
            }
            if lpm.is_local_player(owner) {
                return Some((owner, sid));
            }
        }
        None
    }

    #[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
    pub(crate) fn entities_snapshot_from(core: &GraphwarGameClient) -> Vec<LiveEntityRecord> {
        let pos = core.get_module::<GraphwarPlanePosManager>();
        let soldiers = core.get_module::<SoldierTable>();
        let targets = core.get_module::<GraphwarTargetManager>();
        let teams = core.get_module::<GraphwarTeamManager>();
        let life = core.get_module::<LifeState>();
        let names = core.get_module::<GraphwarNameManager>();
        let graphics = core.get_module::<GraphwarGraphicsManager>();
        let colors = core.get_module::<GraphwarColorManager>();

        let sm = soldiers.borrow();
        let tgt = targets.borrow();
        let tm = teams.borrow();
        let lm = life.borrow();
        let nm = names.borrow();
        let gm = graphics.borrow();
        let cm = colors.borrow();

        let mut out = Vec::new();
        for (eid, coords) in pos.borrow().positions_sorted() {
            let is_target = tgt.contains(eid);
            let owner = sm.get_soldier_owner(eid);
            if !is_target && owner.is_none() {
                continue;
            }
            let team = match tm.get_team(eid) {
                Some(GraphwarTeam::Team2) => 1u8,
                _ => 0u8,
            };
            let alive = lm.get_alive(eid) != Some(false);
            let look_owner = owner.unwrap_or(eid);
            let name = if is_target {
                String::new()
            } else {
                nm.get_name(eid)
                    .or_else(|| nm.get_name(look_owner))
                    .unwrap_or_default()
            };
            let (skin, face, hat) = if is_target {
                (
                    gm.get_skin_graphics(eid)
                        .cloned()
                        .unwrap_or_else(|| "target".to_string()),
                    gm.get_face_graphics(eid).cloned().unwrap_or_default(),
                    gm.get_hat_graphics(eid).cloned().unwrap_or_default(),
                )
            } else {
                (
                    gm.get_skin_graphics(eid)
                        .or_else(|| gm.get_skin_graphics(look_owner))
                        .cloned()
                        .unwrap_or_else(|| "yellow".to_string()),
                    gm.get_face_graphics(eid)
                        .or_else(|| gm.get_face_graphics(look_owner))
                        .cloned()
                        .unwrap_or_else(|| "regular_eyes".to_string()),
                    gm.get_hat_graphics(eid)
                        .or_else(|| gm.get_hat_graphics(look_owner))
                        .cloned()
                        .unwrap_or_else(|| "soldier_helmet".to_string()),
                )
            };
            let color = cm
                .get_color(eid)
                .or_else(|| cm.get_color(look_owner))
                .copied()
                .unwrap_or_else(|| {
                    if team == 1 {
                        GraphwarColor::new(180, 40, 40)
                    } else {
                        GraphwarColor::new(30, 120, 210)
                    }
                });
            out.push(LiveEntityRecord {
                entity_id: eid,
                owner_player_id: owner,
                is_target,
                team,
                pos_x: coords[0],
                pos_y: coords[1],
                radius: coords[2],
                alive,
                dead_since_tick: lm.get_death_tick(eid),
                name,
                skin,
                face,
                hat,
                color,
            });
        }
        out
    }

    #[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
    pub(crate) fn players_snapshot_from(core: &GraphwarGameClient) -> Vec<LivePlayerRecord> {
        let pm = core.get_module::<GraphwarPlayerManager>();
        let sm = core.get_module::<SoldierTable>();
        let tm = core.get_module::<GraphwarTeamManager>();
        let nm = core.get_module::<GraphwarNameManager>();
        let gm = core.get_module::<GraphwarGraphicsManager>();
        let cm = core.get_module::<GraphwarColorManager>();
        let rm = core.get_module::<GraphwarRankManager>();
        let bm = core.get_module::<ComputerPlayers>();

        let players = pm.borrow();
        let soldiers = sm.borrow();
        let teams = tm.borrow();
        let names = nm.borrow();
        let graphics = gm.borrow();
        let colors = cm.borrow();
        let ranks = rm.borrow();
        let bots = bm.borrow();

        let mut soldier_counts: BTreeMap<u32, u8> = BTreeMap::new();
        for (_, owner) in soldiers.pairs() {
            let c = soldier_counts.entry(owner).or_insert(0);
            *c = c.saturating_add(1);
        }

        let mut pids: Vec<(u32, u32)> = players.players.iter().map(|(&p, &c)| (p, c)).collect();
        pids.sort_by_key(|&(p, _)| p);
        let mut out = Vec::with_capacity(pids.len());
        for (pid, cid) in pids {
            let is_bot = bots.is_computer_player(pid)
                || graphics
                    .skins
                    .get(&pid)
                    .is_some_and(|s| s.starts_with("bot_"));
            let bot_tier = bots
                .get(pid)
                .map(|b| i32::from(b.params.tier()))
                .unwrap_or_else(|| if is_bot { 0 } else { -1 });
            out.push(LivePlayerRecord {
                player_id: pid,
                connection_id: cid,
                is_bot,
                bot_tier,
                team: teams.get_team(pid),
                soldiers: soldier_counts.get(&pid).copied().unwrap_or(0),
                name: names.get_name(pid),
                skin: graphics.get_skin_graphics(pid).cloned(),
                face: graphics.get_face_graphics(pid).cloned(),
                hat: graphics.get_hat_graphics(pid).cloned(),
                color: colors.get_color(pid).copied(),
                rank: ranks.get_rank(pid),
            });
        }
        out
    }

    #[cfg(feature = "gdext-bindings")]
    pub(crate) fn team_overview_from(
        core: &GraphwarGameClient,
    ) -> crate::graphwar_draw_util::TeamOverview {
        let container = core.modules.borrow();
        crate::graphwar_draw_util::GraphwarDrawUtil::from_modules(&container)
    }

    /// Returns the number of active thread-local diagnostic sidecar entries for `LiveGameClient`.
    #[cfg(not(feature = "player-build"))]
    pub fn live_client_diag_entry_count() -> usize {
        crate::_scaffold::live_client_diagnostics::entry_count()
    }

    /// Minimal handle to the active client's shared event queue and weak module container.
    pub struct LiveRemoteHost {
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
    }

    impl LiveRemoteHost {
        pub(crate) fn new(
            event_queue: Rc<RefCell<GraphwarEventQueue>>,
            modules: Weak<RefCell<GraphwarModuleContainer>>,
        ) -> Self {
            Self {
                event_queue,
                modules,
            }
        }

        pub fn event_queue(&self) -> &Rc<RefCell<GraphwarEventQueue>> {
            &self.event_queue
        }

        pub fn modules(&self) -> &Weak<RefCell<GraphwarModuleContainer>> {
            &self.modules
        }

        pub fn try_get_module<M: 'static>(&self) -> Option<Rc<RefCell<M>>> {
            GraphwarModuleContainer::get_module_wk::<M>(&self.modules)
        }

        pub fn get_module<M: 'static>(&self) -> Rc<RefCell<M>> {
            self.try_get_module::<M>().unwrap()
        }
    }

    pub struct LiveGameClient {
        backend: Rc<RefCell<GraphwarBackend>>,
        pub remote_host: LiveRemoteHost,
        pub local_player_mgr: Rc<RefCell<GraphwarLocalPlayerManager>>,
        // Standalone clients and the UI share the same owner; GraphwarBackend stores only its client slot.
        pub request_player_on_connect: bool,
        is_replay: bool,
        #[allow(dead_code)]
        received: Rc<RefCell<ReceiveSummary>>,
        pub last_frame_ticks: u32,
    }

    #[cfg(not(feature = "player-build"))]
    impl Drop for LiveGameClient {
        fn drop(&mut self) {
            crate::_scaffold::live_client_diagnostics::remove(self.diag_key());
        }
    }

    impl LiveGameClient {
        fn attach_host(client: &GraphwarGameClient) -> LiveRemoteHost {
            LiveRemoteHost::new(
                client.event_queue.clone(),
                Rc::downgrade(&client.modules),
            )
        }

        #[cfg(not(feature = "player-build"))]
        fn standalone_backend(
            config: Rc<RefCell<GraphwarPlayerConfig>>,
        ) -> (Rc<RefCell<GraphwarBackend>>, Option<PlaneEvents>) {
            let mut backend = GraphwarBackend::new(config);
            let events = PlaneEvents::subscribe(&mut backend);
            (Rc::new(RefCell::new(backend)), Some(events))
        }

        #[cfg(feature = "player-build")]
        fn standalone_backend(
            config: Rc<RefCell<GraphwarPlayerConfig>>,
        ) -> Rc<RefCell<GraphwarBackend>> {
            Rc::new(RefCell::new(GraphwarBackend::new(config)))
        }

        fn attach(
            backend: Rc<RefCell<GraphwarBackend>>,
            #[cfg(not(feature = "player-build"))] plane_events: Option<PlaneEvents>,
            core: &GraphwarGameClient,
            is_replay: bool,
        ) -> Self {
            let remote_host = Self::attach_host(core);
            let local_player_mgr = remote_host.get_module();
            let received = Rc::new(RefCell::new(ReceiveSummary::default()));
            #[cfg(not(feature = "player-build"))]
            {
                let key = Rc::as_ptr(&received) as usize;
                crate::_scaffold::live_client_diagnostics::init(key);
                let receive_probe = (!is_replay).then(|| {
                    let summary = received.clone();
                    ReceiveProbe::new(&core.event_queue, move |event| {
                        summary.borrow_mut().observe(event);
                    })
                });
                if let Some(probe) = &plane_events {
                    probe.reset();
                }
                crate::_scaffold::live_client_diagnostics::with_mut(key, |diag| {
                    diag.receive_probe = receive_probe;
                    diag.plane_events = plane_events;
                });
            }
            Self {
                backend,
                remote_host,
                local_player_mgr,
                received,
                request_player_on_connect: false,
                is_replay,
                last_frame_ticks: 0,
            }
        }

        pub fn connect_network(
            mode: LiveClientMode,
            addr: SocketAddr,
            profile: LocalPlayerProfile,
            request_player_on_connect: bool,
            campaign_level_rank: Option<u32>,
        ) -> Self {
            Self::connect_with_config(
                mode,
                addr,
                Rc::new(RefCell::new(profile.into())),
                request_player_on_connect,
                move || campaign_level_rank,
            )
        }

        pub fn connect_with_config(
            mode: LiveClientMode,
            addr: SocketAddr,
            config: Rc<RefCell<GraphwarPlayerConfig>>,
            request_player_on_connect: bool,
            current_level: impl Fn() -> Option<u32> + 'static,
        ) -> Self {
            #[cfg(not(feature = "player-build"))]
            let (backend, plane_events) = Self::standalone_backend(config);
            #[cfg(feature = "player-build")]
            let backend = Self::standalone_backend(config);
            Self::connect_on(
                backend,
                #[cfg(not(feature = "player-build"))]
                plane_events,
                mode,
                Some(addr),
                request_player_on_connect,
                Some(Box::new(current_level)),
            ).expect("remote client always installs its endpoint")
        }

        /// Connects a live client on an existing shared [`GraphwarBackend`], preserving persistent subscriptions.
        pub fn connect_with_backend(
            backend: Rc<RefCell<GraphwarBackend>>,
            mode: LiveClientMode,
            remote: Option<SocketAddr>,
            request_player_on_connect: bool,
            campaign_level_rank: Option<u32>,
        ) -> Option<Self> {
            Self::connect_on(
                backend,
                #[cfg(not(feature = "player-build"))]
                None,
                mode,
                remote,
                request_player_on_connect,
                Some(Box::new(move || campaign_level_rank)),
            )
        }

        pub(crate) fn connect_on(
            backend: Rc<RefCell<GraphwarBackend>>,
            #[cfg(not(feature = "player-build"))] plane_events: Option<PlaneEvents>,
            mode: LiveClientMode,
            remote: Option<SocketAddr>,
            request_player_on_connect: bool,
            level_override: Option<Box<dyn Fn() -> Option<u32>>>,
        ) -> Option<Self> {
            let mut connected = false;
            let connect = |addr, config| {
                connected = true;
                let mut client = match level_override {
                    None => GraphwarGameClient::new(Some(addr), Some(config)),
                    Some(level) => GraphwarGameClient::with_transport::<TcpStream>(
                        Some(addr), Some(config), Some(level),
                    ),
                };
                client.start_game_recorder();
                client.connect();
                client
            };
            let mut b = backend.borrow_mut();
            if let Some(addr) = remote {
                b.start_client_to_remote_server(&addr, connect);
            } else {
                b.start_client_to_local_server(connect);
            }
            if !connected {
                return None;
            }
            let mut live = Self::attach(
                backend.clone(),
                #[cfg(not(feature = "player-build"))]
                plane_events,
                b.client.as_ref().unwrap(),
                mode == LiveClientMode::Replay,
            );
            live.request_player_on_connect = request_player_on_connect;
            Some(live)
        }

        pub fn from_replay(
            events: Vec<EventInfo>,
            _replay_path: Option<String>,
            profile: LocalPlayerProfile,
        ) -> Self {
            Self::from_replay_with_config(
                events,
                None,
                Rc::new(RefCell::new(profile.into())),
            )
        }

        pub fn from_replay_with_config(
            events: Vec<EventInfo>,
            _replay_path: Option<String>,
            config: Rc<RefCell<GraphwarPlayerConfig>>,
        ) -> Self {
            #[cfg(not(feature = "player-build"))]
            let (backend, plane_events) = Self::standalone_backend(config);
            #[cfg(feature = "player-build")]
            let backend = Self::standalone_backend(config);
            Self::from_replay_on(
                backend,
                #[cfg(not(feature = "player-build"))]
                plane_events,
                events,
            )
        }

        /// Starts replay playback on an existing shared [`GraphwarBackend`], preserving persistent subscriptions.
        pub fn from_replay_with_backend(
            backend: Rc<RefCell<GraphwarBackend>>,
            events: Vec<EventInfo>,
            _replay_path: Option<String>,
        ) -> Self {
            Self::from_replay_on(
                backend,
                #[cfg(not(feature = "player-build"))]
                None,
                events,
            )
        }

        pub(crate) fn from_replay_on(
            backend: Rc<RefCell<GraphwarBackend>>,
            #[cfg(not(feature = "player-build"))] plane_events: Option<PlaneEvents>,
            events: Vec<EventInfo>,
        ) -> Self {
            let mut session = None;
            backend.borrow_mut().start_client_to_replay(events, |core| {
                let live = session.insert(Self::attach(
                    backend.clone(),
                    #[cfg(not(feature = "player-build"))]
                    plane_events,
                    core,
                    true,
                ));
                LiveTarget { live, core }
            });
            session.unwrap()
        }

        /// Save the recorded match prior to disconnecting or exiting the play screen.
        pub fn save_game(&self) {
            if self.is_replay() {
                return;
            }
            let recorder = {
                let backend = self.backend.borrow();
                let Some(client) = &backend.client else { return };
                client.get_module::<crate::graphwar_game_recorder::GraphwarGameRecorder>()
            };
            recorder.borrow_mut().save_game(&crate::_scaffold::replay_store::GameFiles);
        }

        pub fn is_replay(&self) -> bool {
            self.is_replay
        }

        /// Query the server-assigned connection id directly from `GraphwarClientConnectionHandler`.
        pub fn local_connection_id(&self) -> Option<u32> {
            let handler = self
                .remote_host
                .try_get_module::<GraphwarClientConnectionHandler<TcpStream>>()?;
            let id = handler.borrow().connection_id;
            id
        }

        #[cfg(not(feature = "player-build"))]
        fn diag_key(&self) -> usize {
            Rc::as_ptr(&self.received) as usize
        }

        #[cfg(not(feature = "player-build"))]
        fn record_tick_processed(&self) {
            crate::_scaffold::live_client_diagnostics::with_mut(self.diag_key(), |diag| {
                diag.ticks_processed = diag.ticks_processed.wrapping_add(1);
            });
        }

        #[cfg(not(feature = "player-build"))]
        pub fn diag_key_id(&self) -> usize {
            self.diag_key()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn frames_received(&self) -> u64 {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| d.frames_received)
                .unwrap_or(0)
        }

        #[cfg(not(feature = "player-build"))]
        pub fn frames_sent(&self) -> u64 {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| d.frames_sent)
                .unwrap_or(0)
        }

        #[cfg(not(feature = "player-build"))]
        pub fn ticks_processed(&self) -> u64 {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| d.ticks_processed)
                .unwrap_or(0)
        }

        #[cfg(not(feature = "player-build"))]
        pub fn pending_effect_spawns(&self) -> Vec<LiveEffectSpawn> {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| {
                d.pending_effect_spawns.clone()
            })
            .unwrap_or_default()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn clear_pending_effect_spawns(&self) {
            crate::_scaffold::live_client_diagnostics::with_mut(self.diag_key(), |d| {
                d.pending_effect_spawns.clear();
            });
        }

        #[cfg(not(feature = "player-build"))]
        pub fn pending_chat_messages(&self) -> Vec<(u32, String)> {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| {
                d.pending_chat_messages.clone()
            })
            .unwrap_or_default()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn clear_pending_chat_messages(&self) {
            crate::_scaffold::live_client_diagnostics::with_mut(self.diag_key(), |d| {
                d.pending_chat_messages.clear();
            });
        }

        #[cfg(not(feature = "player-build"))]
        pub fn dead_since_tick(&self) -> HashMap<u32, u32> {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| {
                d.dead_since_tick.clone()
            })
            .unwrap_or_default()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn event_counts(&self) -> HashMap<String, u32> {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| {
                d.event_counts.clone()
            })
            .unwrap_or_default()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn event_count(&self, name: &str) -> u32 {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| {
                d.event_counts.get(name).copied().unwrap_or(0)
            })
            .unwrap_or(0)
        }

        #[cfg(not(feature = "player-build"))]
        pub fn last_function_points(&self) -> Option<(u32, f64, f64, f64)> {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| {
                d.last_function_points
            })
            .flatten()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn last_corrected_function(&self) -> String {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| {
                d.last_corrected_function.clone()
            })
            .unwrap_or_default()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn effect_spawn_counts(&self) -> HashMap<String, u32> {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| {
                d.effect_spawn_counts.clone()
            })
            .unwrap_or_default()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn last_effect_pos(&self) -> Option<(f64, f64)> {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| d.last_effect_pos)
                .flatten()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn last_fired_expression(&self) -> String {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| {
                d.last_fired_expression.clone()
            })
            .unwrap_or_default()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn last_fired_soldier(&self) -> Option<u32> {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| {
                d.last_fired_soldier
            })
            .flatten()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn current_obstacles(&self) -> Vec<(f64, f64, f64)> {
            crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |d| {
                d.current_obstacles.clone()
            })
            .unwrap_or_default()
        }

        #[cfg(not(feature = "player-build"))]
        pub fn state_sync_progress(&self) -> usize {
            crate::_scaffold::live_client_diagnostics::with(
                self.diag_key(),
                state_sync_progress_from_diag,
            )
            .unwrap_or(0)
        }

        pub fn module<M: 'static>(&self) -> Rc<RefCell<M>> {
            self.remote_host.get_module::<M>()
        }

        pub fn game_state(&self) -> GameState {
            self.module::<GraphwarGameStateManager>()
                .borrow()
                .game_state()
        }

        pub fn game_state_byte(&self) -> u8 {
            self.game_state() as u8
        }

        pub fn current_tick(&self) -> u32 {
            self.module::<GraphwarTickHandler>().borrow().current_tick()
        }

        pub fn fractional_tick(&self) -> f64 {
            let th = self.module::<GraphwarTickHandler>();
            let guard = th.borrow();
            let elapsed = guard.now().saturating_duration_since(guard.base);
            let rem = elapsed.saturating_sub(guard.elapsed);
            f64::from(guard.current_tick)
                + rem.as_secs_f64() / crate::graphwar_tick_handler::tick_seconds()
        }

        /// Return the frozen clock nanosecond field (`NANOS_PER_SECOND` sentinel when running).
        pub fn tick_override_nanos(&self) -> u32 {
            let th = self.module::<GraphwarTickHandler>();
            let guard = th.borrow();
            match guard.frozen_now {
                Some(now) => now.saturating_duration_since(guard.base).subsec_nanos(),
                None => NANOS_PER_SECOND,
            }
        }

        /// Return the UI pause sentinel (`NANOS_PER_SECOND` when paused, `0` when running).
        pub fn ui_pause_override_nanos(&self) -> u32 {
            if self.is_paused() {
                NANOS_PER_SECOND
            } else {
                0
            }
        }

        pub fn is_paused(&self) -> bool {
            if self.is_replay() {
                self.backend.borrow().is_paused()
            } else {
                self.module::<GraphwarTickHandler>().borrow().is_paused()
            }
        }

        pub fn sync_tick_clock_safe(&mut self) {
            let th = self.module::<GraphwarTickHandler>();
            let mut guard = th.borrow_mut();
            guard.sync_to_now();
        }

        /// Block until the local player joins the server's player table or connection fails.
        pub fn wait_for_players(&mut self) -> bool {
            let backend = self.backend.clone();
            let mut backend = backend.borrow_mut();
            let Some(core) = backend.client.as_mut() else { return false };
            core.wait_for_players::<TcpStream>(|client| self.process_wait_frame(client), std::thread::sleep)
        }

        /// Abort waiting if no local player was requested or if the connection closed or failed.
        fn wait_failed(&self, core: &GraphwarGameClient) -> bool {
            !self.request_player_on_connect
                || matches!(core.get_connection_state(), ConnectionState::Disconnected | ConnectionState::Failed)
                || self.disconnect_reason().is_some()
        }

        pub(crate) fn process_wait_frame(&mut self, core: &mut GraphwarGameClient) -> bool {
            if self.wait_failed(core) {
                return false;
            }
            // One pump may deliver both PlayerInfo and a subsequent disconnect.
            self.process_game_client(core) == 0 || !self.wait_failed(core)
        }

        pub fn connection_state(&self) -> ConnectionState {
            self.backend.borrow().client.as_ref()
                .map_or(ConnectionState::Disconnected, GraphwarGameClient::get_connection_state)
        }

        pub fn disconnect_reason(&self) -> Option<String> {
            self.module::<GraphwarGameStateManager>()
                .borrow()
                .disconnection_reason
                .clone()
        }

        pub fn room_name(&self) -> String {
            self.module::<GraphwarGameStateManager>()
                .borrow()
                .game_name
                .clone()
        }

        pub fn is_locked(&self) -> bool {
            self.module::<GraphwarGameStateManager>().borrow().lock
        }

        pub fn axis_mode(&self) -> AxisMode {
            self.module::<GraphwarModeManager>().borrow().axis_mode
        }

        pub fn function_mode(&self) -> FunctionMode {
            self.module::<GraphwarModeManager>().borrow().function_mode
        }

        pub fn time_mode(&self) -> TimeMode {
            self.module::<GraphwarModeManager>().borrow().time_mode
        }

        pub fn turn_mode(&self) -> TurnMode {
            self.module::<TurnManager>().borrow().get_turn_mode()
        }

        pub fn turn_count(&self) -> u32 {
            self.module::<GraphwarGameStateManager>()
                .borrow()
                .turn_count_u32()
        }

        pub fn turn_limit(&self) -> Option<u32> {
            self.module::<GraphwarGameStateManager>()
                .borrow()
                .turn_limit_opt()
        }

        pub fn end_of_turn_tick(&self) -> Option<u32> {
            self.module::<TurnManager>()
                .borrow()
                .get_end_of_turn_tick()
        }

        /// Return the match outcome stored on `GraphwarGameStateManager` when `EndingGame` entered.
        pub fn game_result(&self) -> Option<GraphwarGameResult> {
            self.module::<GraphwarGameStateManager>().borrow().winner
        }

        /// Encode `Option<GraphwarGameResult>` as a byte (`3` for `None`).
        pub fn winner_byte(&self) -> u8 {
            self.game_result().map_or(3, |result| result as u8)
        }

        pub fn local_player_ids(&self) -> std::cell::Ref<'_, [u32]> {
            std::cell::Ref::map(self.local_player_mgr.borrow(), |local| local.player_ids.as_slice())
        }

        pub fn rank_map(&self) -> HashMap<u32, u32> {
            self.module::<GraphwarRankManager>()
                .borrow()
                .ranks
                .iter()
                .map(|(&k, &v)| (k, v))
                .collect()
        }

        pub fn current_turn_soldiers(&self) -> Vec<u32> {
            self.module::<TurnManager>()
                .borrow()
                .get_current_turn_soldiers()
                .into_iter()
                .filter(|&id| id > 0)
                .collect()
        }

        pub fn pending_function_entries(&self) -> Vec<(u32, u32, String)> {
            let fm = self.module::<GraphwarFunctionManager>();
            let sm = self.module::<SoldierTable>();
            let funcs = fm.borrow();
            let soldiers = sm.borrow();
            let mut out = Vec::new();
            for sid in self.current_turn_soldiers() {
                if let Some(text) = funcs.get_function_text(sid) {
                    let pid = soldiers.get_soldier_owner(sid).unwrap_or(sid);
                    out.push((sid, pid, text));
                }
            }
            out
        }

        pub fn player_names_map(&self) -> HashMap<u32, String> {
            self.module::<GraphwarNameManager>()
                .borrow()
                .names
                .iter()
                .map(|(&k, v)| (k, v.clone()))
                .collect()
        }

        pub fn player_colors_map(&self) -> HashMap<u32, [u8; 3]> {
            self.module::<GraphwarColorManager>()
                .borrow()
                .used
                .iter()
                .map(|(&k, c)| (k, [c.r, c.g, c.b]))
                .collect()
        }

        pub fn all_scheduled_functions(&self) -> Vec<(u32, u32, u32, Vec<(f64, f64)>)> {
            let fm = self.module::<GraphwarFunctionManager>();
            let sm = self.module::<SoldierTable>();
            let cm = self.module::<GraphwarColorManager>();

            let funcs = fm.borrow();
            let soldiers = sm.borrow();
            let colors = cm.borrow();

            let mut out = Vec::new();
            for id in funcs.all_owner_ids() {
                let (Some(pts), Some(atick)) = (
                    funcs.get_function_points(id),
                    funcs.get_function_active_tick(id),
                ) else {
                    continue;
                };
                if pts.is_empty() {
                    continue;
                }
                let packed = crate::function_drawer::function_color(id, &soldiers, &colors);
                out.push((id, atick, packed, pts));
            }
            out
        }

        pub fn alive_teams(&self) -> (bool, bool) {
            let life = self.module::<LifeState>();
            let teams = self.module::<GraphwarTeamManager>();
            let l = life.borrow();
            let t = teams.borrow();
            let mut t1 = false;
            let mut t2 = false;
            for eid in l.get_all_entities() {
                if l.get_alive(eid) == Some(true) {
                    match t.get_team(eid) {
                        Some(GraphwarTeam::Team1) => t1 = true,
                        Some(GraphwarTeam::Team2) => t2 = true,
                        None => {}
                    }
                }
            }
            (t1, t2)
        }

        /// Query `(active_soldier, is_local_human, function_text)` matching `GraphwarFunctionInput::process`.
        pub fn function_input_turn_info(&self) -> (Option<u32>, bool, String) {
            let backend = self.backend.borrow();
            let Some(client) = backend.client.as_ref() else { return (None, false, String::new()) };
            let (active, local, _, _) = crate::graphwar_function_input::live_input_turn(client);
            let text = active.and_then(|sid| {
                client.get_module::<GraphwarFunctionManager>().borrow().get_function_text(sid)
            }).unwrap_or_default();
            (active, local, text)
        }

        /// Return `(player_id, soldier_id)` of the local human player currently on turn, if any.
        pub fn active_local_human_turn(&self) -> Option<(u32, u32)> {
            if self.is_replay() || self.game_state() != GameState::WaitingForFunctions {
                return None;
            }
            let turns = self.module::<TurnManager>();
            let soldiers = self.module::<SoldierTable>();
            let bots = self.module::<ComputerPlayers>();
            let life = self.module::<LifeState>();
            let cur_soldiers = turns.borrow().get_current_turn_soldiers();
            let sm = soldiers.borrow();
            let bm = bots.borrow();
            let lm = life.borrow();
            for sid in cur_soldiers {
                if lm.get_alive(sid) != Some(true) {
                    continue;
                }
                let Some(owner) = sm.get_soldier_owner(sid) else {
                    continue;
                };
                if bm.is_computer_player(owner) {
                    continue;
                }
                if self.local_player_mgr.borrow().is_local_player(owner) {
                    return Some((owner, sid));
                }
            }
            None
        }

        pub fn send_function_update(&mut self, expr: &str) -> bool {
            if self.is_replay() {
                return false;
            }
            self.backend.borrow_mut().client.as_mut().is_some_and(|c| c.update_function(expr))
        }

        pub fn send_function_fire(&mut self, expr: &str) -> bool {
            if self.is_replay() {
                return false;
            }
            self.backend.borrow_mut().client.as_mut().is_some_and(|c| c.fire_function(expr))
        }

        pub fn send_start_game(&mut self) -> bool {
            !self.is_replay()
                && self.backend.borrow_mut().button_pressed("start_game")
                    == crate::graphwar_backend::BackendButtonAction::GameStartRequest
        }

        pub fn send_add_bot(&mut self, level: u32) -> bool {
            self.backend.borrow_mut().request_add_bot(level)
        }

        pub fn send_change_team(&mut self, player_id: u32) -> bool {
            !self.is_replay()
                && self.backend.borrow_mut().request_team_change(player_id)
        }

        pub fn send_remove_player(&mut self, player_id: u32) -> bool {
            !self.is_replay()
                && self.backend.borrow_mut().request_remove_player(player_id)
        }

        pub fn send_add_soldier(&mut self, player_id: u32) -> bool {
            !self.is_replay()
                && self.backend.borrow_mut().request_add_soldier(player_id)
        }

        pub fn send_remove_soldier(&mut self, player_id: u32) -> bool {
            !self.is_replay()
                && self.backend.borrow_mut().request_remove_soldier(player_id)
        }

        pub fn send_axis_mode_change(&mut self) -> bool {
            !self.is_replay()
                && self.backend.borrow_mut().request_axis_mode_change()
        }

        pub fn send_function_mode_change(&mut self) -> bool {
            !self.is_replay()
                && self.backend.borrow_mut().request_function_mode_change()
        }

        pub fn send_turn_mode_change(&mut self) -> bool {
            !self.is_replay()
                && self.backend.borrow_mut().request_turn_mode_change()
        }

        pub fn send_time_mode_change(&mut self) -> bool {
            !self.is_replay()
                && self.backend.borrow_mut().request_time_mode_change()
        }

        pub fn send_game_name(&mut self, name: &str) -> bool {
            !self.is_replay()
                && self.backend.borrow_mut().set_game_name(name.to_owned())
        }

        /// Queue an explicit `LockRequest` (used by standalone network probes; UI toggles via `GraphwarBackend`).
        pub fn send_lock(&mut self, lock: bool) -> bool {
            if self.is_replay() {
                return false;
            }
            self.remote_host
                .event_queue()
                .borrow_mut()
                .add_event(GraphwarEvent::LockRequest(ge::LockRequestEvent { lock }));
            true
        }

        pub fn send_chat(&mut self, message: &str) -> bool {
            !self.is_replay()
                && self.backend.borrow_mut().client.as_mut()
                    .is_some_and(|c| c.send_chat_message(message.to_owned()))
        }

        /// Close the active client connection and cancel pending bot worker tasks.
        pub fn disconnect(&mut self) {
            if !self.is_replay() {
                if let Some(client) = self.backend.borrow().client.as_ref() {
                    client.disconnect();
                }
            }
            self.cancel_pending();
        }

        pub fn cancel_pending(&self) {
            self.module::<ComputerPlayers>()
                .borrow_mut()
                .cancel_pending();
        }

        pub fn process(&mut self) -> u32 {
            let backend = self.backend.clone();
            let mut backend = backend.borrow_mut();
            let GraphwarBackend { replay, client, .. } = &mut *backend;
            let Some(core) = client else { return 0 };
            if let Some(player) = replay {
                self.process_replay_player(player, core);
            }
            self.process_game_client(core)
        }

        pub(crate) fn process_replay_player(
            &mut self,
            player: &mut GraphwarReplayPlayer,
            core: &mut GraphwarGameClient,
        ) {
            player.process(&mut LiveTarget { live: self, core });
        }

        pub(crate) fn process_game_client(&mut self, core: &mut GraphwarGameClient) -> u32 {
            self.last_frame_ticks = core.process_with(|client| {
                #[cfg(not(feature = "player-build"))]
                self.record_tick_processed();
                self.drain_events(client);
            }).ticks;
            self.last_frame_ticks
        }

        #[cfg(not(feature = "player-build"))]
        fn update_receive_summary(&mut self, from_network: bool) {
            let mut received = self.received.borrow_mut();
            crate::_scaffold::live_client_diagnostics::with_mut(self.diag_key(), |diag| {
                flush_receive_summary(&mut received, diag, from_network);
            });
        }

        fn step_single_tick(&mut self, core: &GraphwarGameClient) {
            core.tick();
            #[cfg(not(feature = "player-build"))]
            self.record_tick_processed();
        }

        /// Inject an inbound [`GraphwarEvent`] directly into the underlying client for standalone probes.
        pub fn dispatch_inbound_event(&mut self, ev: GraphwarEvent) {
            let backend = self.backend.clone();
            if let Some(core) = &backend.borrow().client {
                self.inject_observed(core, ev);
            };
        }

        fn inject_observed(&mut self, core: &GraphwarGameClient, ev: GraphwarEvent) {
            #[cfg(not(feature = "player-build"))]
            {
                self.received.borrow_mut().observe(&ev);
                self.update_receive_summary(false);
            }
            core.inject_event(ev);
        }

        pub fn drain_client_events(&mut self) {
            let backend = self.backend.clone();
            if let Some(core) = backend.borrow_mut().client.as_mut() {
                self.drain_events(core);
            };
        }

        fn drain_events(&mut self, core: &mut GraphwarGameClient) {
            #[cfg(not(feature = "player-build"))]
            if let Some(probe) = crate::_scaffold::live_client_diagnostics::with(
                self.diag_key(),
                |diag| diag.receive_probe.clone(),
            )
            .flatten()
            {
                probe.during(|| self.process_pending(core));
                return;
            }
            self.process_pending(core);
        }

        fn process_pending(&mut self, core: &mut GraphwarGameClient) {
            let is_replay = self.is_replay();

            // Spectator probes may suppress automatic NewPlayerRequest emission.
            let request = self.request_player_on_connect;
            while let Some((entry, _)) = core.event_handler.process_next_event_if(|event| {
                request || !matches!(event, GraphwarEvent::NewPlayerRequest(_))
            }) {
                if let GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state }) = &entry
                {
                    if !is_replay
                        && *game_state
                            == crate::graphwar_game_state_manager::GraphwarGameState::Setup
                    {
                        self.module::<ComputerPlayers>()
                            .borrow_mut()
                            .cancel_pending();
                    }
                }
                #[cfg(not(feature = "player-build"))]
                crate::_scaffold::live_client_diagnostics::with_mut(self.diag_key(), |diag| {
                    observe_dispatched_event(core, &entry, is_replay, diag);
                });
            }
            #[cfg(not(feature = "player-build"))]
            if !is_replay {
                self.update_receive_summary(true);
            }
        }

        // ---- Replay playback controls ----

        fn reset_managers_for_replay_rewind(&mut self) {
            let mut backend = self.backend.borrow_mut();
            backend.client = Some(GraphwarGameClient::new(
                None,
                Some(backend.player_config.clone()),
            ));
            backend.resubscribe_to_events();
            let core = backend.client.as_mut().unwrap();
            self.remote_host = Self::attach_host(core);
            #[cfg(not(feature = "player-build"))]
            if let Some(probe) = crate::_scaffold::live_client_diagnostics::with(
                self.diag_key(),
                |diag| diag.plane_events.clone(),
            )
            .flatten()
            {
                probe.reset();
            }
            self.local_player_mgr = self.module::<GraphwarLocalPlayerManager>();
            #[cfg(not(feature = "player-build"))]
            crate::_scaffold::live_client_diagnostics::reset_for_replay_rewind(self.diag_key());
        }

        fn with_player<R>(
            &mut self,
            run: impl FnOnce(&mut GraphwarReplayPlayer, &mut LiveTarget<'_>) -> R,
        ) -> Option<R> {
            let backend = self.backend.clone();
            let mut backend = backend.borrow_mut();
            let GraphwarBackend { replay, client, .. } = &mut *backend;
            Some(run(
                replay.as_mut()?,
                &mut LiveTarget {
                    live: self,
                    core: client.as_mut()?,
                },
            ))
        }

        pub fn replay_player(&self) -> Option<std::cell::Ref<'_, GraphwarReplayPlayer>> {
            let backend = self.backend.borrow();
            std::cell::Ref::filter_map(backend, |b| b.replay.as_ref()).ok()
        }

        pub fn replay_toggle_pause(&mut self) -> bool {
            let mut backend = self.backend.borrow_mut();
            backend.toggle_replay_pause();
            backend.is_paused()
        }

        pub fn replay_set_paused(&mut self, paused: bool) -> bool {
            let mut backend = self.backend.borrow_mut();
            if paused {
                backend.pause_replay();
            } else if backend.is_paused() {
                backend.toggle_replay_pause();
            }
            backend.is_paused()
        }

        pub fn replay_first_checkpoint(&mut self) {
            let backend = self.backend.clone();
            backend.borrow_mut().go_to_first_replay_checkpoint(|core| LiveTarget { live: self, core });
        }

        pub fn replay_next_checkpoint(&mut self) {
            let backend = self.backend.clone();
            backend.borrow_mut().go_to_next_replay_checkpoint(|core| LiveTarget { live: self, core });
        }

        pub fn replay_prev_checkpoint(&mut self) {
            let backend = self.backend.clone();
            backend.borrow_mut().go_to_previous_replay_checkpoint(|core| LiveTarget { live: self, core });
        }

        pub fn replay_next_tick(&mut self) {
            let backend = self.backend.clone();
            backend.borrow_mut().advance_replay_tick(|core| LiveTarget { live: self, core });
        }

        /// Seek to an arbitrary `target_tick`, including events recorded at `target_tick`.
        pub fn replay_seek_tick(&mut self, target_tick: u32) {
            if !self.is_replay() {
                return;
            }
            let current = self.current_tick();
            if target_tick < current {
                self.reset_managers_for_replay_rewind();
            }
            self.with_player(|player, client| {
                if target_tick < current {
                    player.cursor = None;
                    player.tick = 0;
                    let first_tick = player.events.first().map_or(0, |e| e.tick);
                    client.set_tick_handler_tick(first_tick.min(target_tick));
                }
                if target_tick != current {
                    player.inject_events(player.next_index(), target_tick, client);
                }
                player.process(client);
                if target_tick != current {
                    player.pause(client);
                }
                client.process_replay_events();
            });
        }

        /// Deterministic multi-tick advance used by headless selftests and frame capture.
        pub fn replay_advance_ticks(&mut self, ticks: u32) -> u32 {
            self.with_player(|player, client| {
                for _ in 0..ticks {
                    client.game_client_step();
                    player.process(client);
                    client.process_replay_events();
                }
                client.sync_tick_clock();
                ticks
            })
            .unwrap_or(0)
        }

        pub fn replay_end_tick(&self) -> u32 {
            self.replay_player()
                .as_ref()
                .and_then(|p| p.events.last())
                .map_or(0, |e| e.tick)
        }

        pub fn replay_event_count(&self) -> usize {
            self.replay_player().map_or(0, |p| p.events.len())
        }

        pub fn replay_checkpoints(&self) -> Vec<u32> {
            self.replay_player()
                .map(|p| p.checkpoints.clone())
                .unwrap_or_default()
        }

        // ---- Rendering and UI snapshot queries ----

        pub fn entities_snapshot(&self) -> Vec<LiveEntityRecord> {
            let pos = self.module::<GraphwarPlanePosManager>();
            let soldiers = self.module::<SoldierTable>();
            let targets = self.module::<GraphwarTargetManager>();
            let teams = self.module::<GraphwarTeamManager>();
            let life = self.module::<LifeState>();
            let names = self.module::<GraphwarNameManager>();
            let graphics = self.module::<GraphwarGraphicsManager>();
            let colors = self.module::<GraphwarColorManager>();

            let sm = soldiers.borrow();
            let tgt = targets.borrow();
            let tm = teams.borrow();
            let lm = life.borrow();
            let nm = names.borrow();
            let gm = graphics.borrow();
            let cm = colors.borrow();

            let mut out = Vec::new();
            for (eid, coords) in pos.borrow().positions_sorted() {
                let is_target = tgt.contains(eid);
                let owner = sm.get_soldier_owner(eid);
                if !is_target && owner.is_none() {
                    continue;
                }
                let team = match tm.get_team(eid) {
                    Some(GraphwarTeam::Team2) => 1u8,
                    _ => 0u8,
                };
                let alive = lm.get_alive(eid) != Some(false);
                let look_owner = owner.unwrap_or(eid);
                let name = if is_target {
                    String::new()
                } else {
                    nm.get_name(eid)
                        .or_else(|| nm.get_name(look_owner))
                        .unwrap_or_default()
                };
                let (skin, face, hat) = if is_target {
                    (
                        gm.get_skin_graphics(eid)
                            .cloned()
                            .unwrap_or_else(|| "target".to_string()),
                        gm.get_face_graphics(eid).cloned().unwrap_or_default(),
                        gm.get_hat_graphics(eid).cloned().unwrap_or_default(),
                    )
                } else {
                    (
                        gm.get_skin_graphics(eid)
                            .or_else(|| gm.get_skin_graphics(look_owner))
                            .cloned()
                            .unwrap_or_else(|| "yellow".to_string()),
                        gm.get_face_graphics(eid)
                            .or_else(|| gm.get_face_graphics(look_owner))
                            .cloned()
                            .unwrap_or_else(|| "regular_eyes".to_string()),
                        gm.get_hat_graphics(eid)
                            .or_else(|| gm.get_hat_graphics(look_owner))
                            .cloned()
                            .unwrap_or_else(|| "soldier_helmet".to_string()),
                    )
                };
                let color = cm
                    .get_color(eid)
                    .or_else(|| cm.get_color(look_owner))
                    .copied()
                    .unwrap_or_else(|| {
                        if team == 1 {
                            GraphwarColor::new(180, 40, 40)
                        } else {
                            GraphwarColor::new(30, 120, 210)
                        }
                    });
                out.push(LiveEntityRecord {
                    entity_id: eid,
                    owner_player_id: owner,
                    is_target,
                    team,
                    pos_x: coords[0],
                    pos_y: coords[1],
                    radius: coords[2],
                    alive,
                    dead_since_tick: lm.get_death_tick(eid),
                    name,
                    skin,
                    face,
                    hat,
                    color,
                });
            }
            out
        }

        pub fn players_snapshot(&self) -> Vec<LivePlayerRecord> {
            let pm = self.module::<GraphwarPlayerManager>();
            let sm = self.module::<SoldierTable>();
            let tm = self.module::<GraphwarTeamManager>();
            let nm = self.module::<GraphwarNameManager>();
            let gm = self.module::<GraphwarGraphicsManager>();
            let cm = self.module::<GraphwarColorManager>();
            let rm = self.module::<GraphwarRankManager>();
            let bm = self.module::<ComputerPlayers>();

            let players = pm.borrow();
            let soldiers = sm.borrow();
            let teams = tm.borrow();
            let names = nm.borrow();
            let graphics = gm.borrow();
            let colors = cm.borrow();
            let ranks = rm.borrow();
            let bots = bm.borrow();

            let mut soldier_counts: BTreeMap<u32, u8> = BTreeMap::new();
            for (_, owner) in soldiers.pairs() {
                let c = soldier_counts.entry(owner).or_insert(0);
                *c = c.saturating_add(1);
            }

            let mut pids: Vec<(u32, u32)> = players.players.iter().map(|(&p, &c)| (p, c)).collect();
            pids.sort_by_key(|&(p, _)| p);
            let mut out = Vec::with_capacity(pids.len());
            for (pid, cid) in pids {
                let is_bot = bots.is_computer_player(pid)
                    || graphics
                        .skins
                        .get(&pid)
                        .is_some_and(|s| s.starts_with("bot_"));
                let bot_tier = bots
                    .get(pid)
                    .map(|b| i32::from(b.params.tier()))
                    .unwrap_or_else(|| if is_bot { 0 } else { -1 });
                out.push(LivePlayerRecord {
                    player_id: pid,
                    connection_id: cid,
                    is_bot,
                    bot_tier,
                    team: teams.get_team(pid),
                    soldiers: soldier_counts.get(&pid).copied().unwrap_or(0),
                    name: names.get_name(pid),
                    skin: graphics.get_skin_graphics(pid).cloned(),
                    face: graphics.get_face_graphics(pid).cloned(),
                    hat: graphics.get_hat_graphics(pid).cloned(),
                    color: colors.get_color(pid).copied(),
                    rank: ranks.get_rank(pid),
                });
            }
            out
        }

        pub fn active_function_count(&self) -> usize {
            self.module::<GraphwarFunctionManager>()
                .borrow()
                .get_active_functions_on_tick(self.current_tick())
                .len()
        }

        pub fn active_functions_snapshot(&self) -> Vec<(u32, u32, u32, Vec<(f64, f64)>)> {
            let tick = self.current_tick();
            let fm = self.module::<GraphwarFunctionManager>();
            let sm = self.module::<SoldierTable>();
            let cm = self.module::<GraphwarColorManager>();

            let funcs = fm.borrow();
            let soldiers = sm.borrow();
            let colors = cm.borrow();

            let active = funcs.get_active_functions_on_tick(tick);
            let mut out = Vec::with_capacity(active.len());
            for id in active {
                let (Some(pts), Some(atick)) = (
                    funcs.get_function_points(id),
                    funcs.get_function_active_tick(id),
                ) else {
                    continue;
                };
                let packed = crate::function_drawer::function_color(id, &soldiers, &colors);
                out.push((id, atick, packed, pts));
            }
            out
        }

        /// Drain captured plane refresh events for headless probes.
        pub fn take_plane_events(&self) -> Vec<GraphwarEvent> {
            #[cfg(not(feature = "player-build"))]
            {
                crate::_scaffold::live_client_diagnostics::with(self.diag_key(), |diag| {
                    diag.plane_events
                        .as_ref()
                        .map(PlaneEvents::take)
                        .unwrap_or_default()
                })
                .unwrap_or_default()
            }
            #[cfg(feature = "player-build")]
            {
                Vec::new()
            }
        }

        pub fn team_overview(&self) -> crate::graphwar_draw_util::TeamOverview {
            let modules = self.remote_host.modules().upgrade().unwrap();
            let container = modules.borrow();
            crate::graphwar_draw_util::GraphwarDrawUtil::from_modules(&container)
        }

        pub fn mirror_x(&self) -> bool {
            crate::entity_drawer::team_mirror(self.team_overview().packed())
        }
    }

    // Borrows the client slot directly alongside LiveGameClient while GraphwarBackend is mutably borrowed.
    struct LiveTarget<'a> {
        live: &'a mut LiveGameClient,
        core: &'a mut GraphwarGameClient,
    }

    impl ReplayInjectTarget for LiveTarget<'_> {
        fn dispatch_replay_event(&mut self, ev: &EventInfo) {
            self.live.inject_observed(self.core, ev.event.clone());
        }

        fn process_replay_events(&mut self) {
            self.live.drain_events(self.core);
        }

        fn game_state_byte(&self) -> u8 {
            self.core.game_state_byte()
        }

        fn tick_handler_tick(&self) -> u32 {
            self.core.tick_handler_tick()
        }

        fn set_tick_handler_tick(&mut self, tick: u32) {
            self.core.set_tick_handler_tick(tick);
        }

        fn tick_handler_step(&mut self) {
            self.core.tick_handler_step();
            #[cfg(not(feature = "player-build"))]
            self.live.record_tick_processed();
        }

        fn game_client_step(&mut self) {
            self.live.step_single_tick(self.core);
        }

        fn sync_tick_clock(&mut self) {
            self.core.sync_tick_clock();
        }

        fn tick_handler_base_nanos(&self) -> u32 {
            self.core.tick_handler_base_nanos()
        }

        fn freeze_tick_handler(&mut self) {
            self.core.freeze_tick_handler();
        }

        fn toggle_tick_clock(&mut self) {
            self.core.toggle_tick_clock();
        }
    }
}
